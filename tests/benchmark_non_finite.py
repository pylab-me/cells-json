"""Compare baseline and candidate on the same runner, data and backend dependencies.
在同一 Runner、数据集与后端依赖下比较基线及候选版本。
"""

import argparse
import gc
import inspect
import io
import json
import os
import platform
import statistics
import subprocess
import sys
import timeit
import tracemalloc
from decimal import Decimal
from pathlib import Path


def worker(candidate):
    """Measure encoding correctness, throughput and traced memory. / 测量编码正确性、吞吐量及可追踪内存。"""
    import orjson

    from cells import json as cells_json
    from cells.json import adapter

    supports_policy = "non_finite" in inspect.signature(cells_json.UniversalSerializer).parameters
    data = {
        "finite": {"values": [i / 10 for i in range(2000)]},
        "mixed": [{"id": i, "amount": Decimal("12.30"), "label": "中文"} for i in range(500)],
        "non_finite": {"values": [float("nan"), float("inf"), -float("inf")] * 500},
        "large": {"values": [i / 10 for i in range(20000)]},
    }
    rows = []
    for backend in ("json", "orjson"):
        for name, payload in data.items():
            for policy in ("null", "error"):
                if not supports_policy and policy == "error":
                    continue
                if name == "non_finite" and policy == "error":
                    continue
                options = {"backend": backend, "ensure_ascii": False, "separators": (",", ":")}
                if supports_policy:
                    options["non_finite"] = policy

                def encode(payload=payload, options=options):
                    return cells_json.dumps(payload, **options)

                output = encode()
                if name == "non_finite":
                    expected = {"values": [None] * 1500}
                    equivalent = json.loads(output) == expected
                    if candidate:
                        assert equivalent
                else:
                    expected = (
                        payload
                        if name in ("finite", "large")
                        else [{"id": i, "amount": 12.3, "label": "中文"} for i in range(500)]
                    )
                    equivalent = json.loads(output) == expected
                    assert equivalent
                gc.collect()
                number = 10 if name == "large" else 100
                median = statistics.median(timeit.repeat(encode, repeat=5, number=number))
                gc.collect()
                tracemalloc.start()
                encode()
                _, peak = tracemalloc.get_traced_memory()
                tracemalloc.stop()
                rows.append(
                    {
                        "backend": backend,
                        "scenario": name,
                        "policy": policy,
                        "equivalent": equivalent,
                        "ops": number / median,
                        "peak": peak,
                    }
                )

    # Measure the public streaming helper with a sink, not StringIO accumulation.
    # 使用丢弃输出的流测量流式写入，避免 StringIO 累积造成的内存干扰。
    class Sink:
        def write(self, chunk):
            return len(chunk)

    payload = data["large"]
    for policy in ("null", "error"):
        if policy == "error" and not supports_policy:
            continue
        config = {"non_finite": policy} if supports_policy else {}
        serializer = cells_json.UniversalSerializer(**config)
        expected = io.StringIO()
        serializer.dump(payload, expected)
        assert json.loads(expected.getvalue()) == payload

        def stream(serializer=serializer, payload=payload):
            serializer.dump(payload, Sink())

        median = statistics.median(timeit.repeat(stream, repeat=5, number=10))
        gc.collect()
        tracemalloc.start()
        stream()
        _, peak = tracemalloc.get_traced_memory()
        tracemalloc.stop()
        rows.append(
            {
                "backend": "json",
                "scenario": "stream_large",
                "policy": policy,
                "equivalent": True,
                "ops": 10 / median,
                "peak": peak,
            }
        )

    # Diagnostic-only ablation. Never change the production correctness contract.
    # 仅用于消融实验，生产代码的正确性约束保持不变。
    guard = getattr(adapter, "_check_null_key_collisions", None)
    if guard is not None:
        for name in ("finite", "mixed", "non_finite", "large"):
            payload = data[name]

            def encode_default(payload=payload):
                return cells_json.dumps(payload, backend="orjson", ensure_ascii=False)

            expected = encode_default()
            number = 20 if name == "large" else 300
            enabled, disabled = [], []
            for index in range(7):
                # Alternate order to reduce thermal/scheduling drift. / 交替测试顺序以降低环境漂移。
                try:
                    for active in (True, False) if index % 2 == 0 else (False, True):
                        adapter._check_null_key_collisions = guard if active else lambda _: None
                        assert encode_default() == expected
                        elapsed = timeit.timeit(encode_default, number=number)
                        (enabled if active else disabled).append(number / elapsed)
                finally:
                    adapter._check_null_key_collisions = guard
            rows.append(
                {
                    "backend": "orjson",
                    "scenario": name,
                    "policy": "guard_ablation",
                    "equivalent": True,
                    "ops": statistics.median(enabled),
                    "without_guard": statistics.median(disabled),
                    "peak": 0,
                }
            )

    if supports_policy:
        for backend in ("json", "orjson"):
            try:
                cells_json.dumps(data["non_finite"], backend=backend, non_finite="error")
            except cells_json.JSONEncodeError:
                pass
            else:
                raise AssertionError(f"{backend} did not reject non-finite values")
    return {
        "version": cells_json.__VERSION__,
        "orjson": orjson.__version__,
        "supports_policy": supports_policy,
        "rows": rows,
    }


def run(source, candidate):
    """Run each source tree in its own interpreter process. / 在独立解释器进程中运行每份源码。"""
    env = dict(os.environ, PYTHONPATH=str(source.resolve()))
    output = subprocess.check_output(
        [
            sys.executable,
            str(Path(__file__).resolve()),
            "--worker",
            "candidate" if candidate else "baseline",
        ],
        cwd=source,
        env=env,
        text=True,
        encoding="utf-8",
    )
    return json.loads(output)


def compare(baseline, candidate, report):
    """Report comparable results only. / 仅报告输出语义可比较的性能结果。"""
    before, after = run(baseline, False), run(candidate, True)
    assert before["orjson"] == after["orjson"]
    previous = {
        (r["backend"], r["scenario"], r["policy"]): r
        for r in before["rows"]
        if r["policy"] != "guard_ablation"
    }
    lines = [
        "# Non-finite policy regression benchmark",
        "",
        f"- Baseline: {before['version']} ({baseline})",
        f"- Candidate: {after['version']} ({candidate})",
        f"- Python: {platform.python_version()}; orjson: {after['orjson']}",
        f"- Platform: {platform.platform()}",
        "- Median of five repeats (100 serializations, 10 for large workloads). Equal decoded outputs required for a ratio.",
        "- Peak memory: Python allocations traced for one call; excludes untracked native allocations.",
        "- Strict mode compares the same policy across versions; unsupported baseline policies are n/a.",
        "",
        "| Backend | Scenario | Policy | Baseline ops/s | Candidate ops/s | Ratio | Baseline peak KiB | Candidate peak KiB |",
        "|---|---|---|---:|---:|---:|---:|---:|",
    ]
    for row in after["rows"]:
        if row["policy"] == "guard_ablation":
            continue
        key = (row["backend"], row["scenario"], row["policy"])
        base = previous.get(key)
        comparable = base is not None and base["equivalent"] and row["equivalent"]
        ratio = f"{row['ops'] / base['ops']:.3f}x" if comparable else "n/a"
        old_ops = f"{base['ops']:.1f}" if comparable else "n/a"
        old_peak = f"{base['peak'] / 1024:.1f}" if comparable else "n/a"
        lines.append(
            f"| {row['backend']} | {row['scenario']} | {row['policy']} | {old_ops} | "
            f"{row['ops']:.1f} | {ratio} | {old_peak} | {row['peak'] / 1024:.1f} |"
        )
    lines += [
        "",
        "## Collision-guard ablation (diagnostic only)",
        "",
        "| Version | Scenario | Guard enabled ops/s | Guard disabled ops/s | Enabled / disabled |",
        "|---|---|---:|---:|---:|",
    ]
    for label, measurement in (("baseline", before), ("candidate", after)):
        for row in measurement["rows"]:
            if row["policy"] == "guard_ablation":
                lines.append(
                    f"| {label} | {row['scenario']} | {row['ops']:.1f} | "
                    f"{row['without_guard']:.1f} | {row['ops'] / row['without_guard']:.3f}x |"
                )
    lines += [
        "",
        "Strict rejection of non-finite values: verified on both candidate backends.",
        "No hard throughput threshold: runner variance must be considered when reviewing results.",
        "",
    ]
    report.write_text("\n".join(lines), encoding="utf-8")
    print("\n".join(lines))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", type=Path)
    parser.add_argument("--candidate", type=Path, default=Path.cwd())
    parser.add_argument("--report", type=Path, default=Path("benchmark-non-finite.md"))
    parser.add_argument("--worker", choices=["baseline", "candidate"])
    args = parser.parse_args()
    if args.worker:
        print(json.dumps(worker(args.worker == "candidate")))
    else:
        compare(args.baseline, args.candidate, args.report)
