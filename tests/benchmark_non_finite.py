"""Compare baseline and candidate on the same runner, data and backend dependencies.
在同一 Runner、数据集与后端依赖下比较基线及候选版本。
"""

import argparse
import gc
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
    from cells import json as cells_json
    import orjson

    data = {
        "finite": {"values": [i / 10 for i in range(2000)]},
        "mixed": [{"id": i, "amount": Decimal("12.30"), "label": "中文"} for i in range(500)],
        "non_finite": {"values": [float("nan"), float("inf"), -float("inf")] * 500},
    }
    rows = []
    for backend in ("json", "orjson"):
        for name, payload in data.items():
            for policy in ("null", "error"):
                if not candidate and policy == "error":
                    continue
                if name == "non_finite" and policy == "error":
                    continue
                options = {"backend": backend, "ensure_ascii": False, "separators": (",", ":")}
                if candidate:
                    options["non_finite"] = policy
                def encode():
                    return cells_json.dumps(payload, **options)

                output = encode()
                if name == "non_finite":
                    expected = {"values": [None] * 1500}
                    equivalent = json.loads(output) == expected
                    if candidate:
                        assert equivalent
                else:
                    expected = (
                        payload if name == "finite"
                        else [{"id": i, "amount": 12.3, "label": "中文"} for i in range(500)]
                    )
                    equivalent = json.loads(output) == expected
                    assert equivalent
                gc.collect()
                median = statistics.median(timeit.repeat(encode, repeat=5, number=100))
                gc.collect()
                tracemalloc.start()
                encode()
                _, peak = tracemalloc.get_traced_memory()
                tracemalloc.stop()
                rows.append({
                    "backend": backend, "scenario": name, "policy": policy,
                    "equivalent": equivalent, "ops": 100 / median, "peak": peak,
                })
    if candidate:
        for backend in ("json", "orjson"):
            try:
                cells_json.dumps(data["non_finite"], backend=backend, non_finite="error")
            except cells_json.JSONEncodeError:
                pass
            else:
                raise AssertionError(f"{backend} did not reject non-finite values")
    return {"version": cells_json.__VERSION__, "orjson": orjson.__version__, "rows": rows}


def run(source, candidate):
    """Run each source tree in its own interpreter process. / 在独立解释器进程中运行每份源码。"""
    env = dict(os.environ, PYTHONPATH=str(source.resolve()))
    output = subprocess.check_output(
        [sys.executable, str(Path(__file__).resolve()), "--worker", "candidate" if candidate else "baseline"],
        cwd=source, env=env, text=True, encoding="utf-8",
    )
    return json.loads(output)


def compare(baseline, candidate, report):
    """Report comparable results only. / 仅报告输出语义可比较的性能结果。"""
    before, after = run(baseline, False), run(candidate, True)
    assert before["orjson"] == after["orjson"]
    previous = {(r["backend"], r["scenario"], r["policy"]): r for r in before["rows"]}
    lines = [
        "# Non-finite policy regression benchmark", "",
        f"- Baseline: {before['version']} ({baseline})",
        f"- Candidate: {after['version']} ({candidate})",
        f"- Python: {platform.python_version()}; orjson: {after['orjson']}",
        f"- Platform: {platform.platform()}",
        "- Median of five repeats, 100 serializations each. Equivalent decoded outputs required for a ratio.",
        "- Peak memory: Python allocations traced for one call; excludes untracked native allocations.",
        "- Strict-mode ratio compares with candidate null mode, not with an unavailable baseline policy.",
        "", "| Backend | Scenario | Policy | Baseline ops/s | Candidate ops/s | Ratio | Baseline peak KiB | Candidate peak KiB |",
        "|---|---|---|---:|---:|---:|---:|---:|",
    ]
    for row in after["rows"]:
        key = (row["backend"], row["scenario"], row["policy"])
        base = previous.get(key)
        if row["policy"] == "error":
            base = next(r for r in after["rows"] if (
                r["backend"], r["scenario"], r["policy"]
            ) == (row["backend"], row["scenario"], "null"))
        comparable = base is not None and base["equivalent"] and row["equivalent"]
        ratio = f"{row['ops'] / base['ops']:.3f}x" if comparable else "n/a"
        old_ops = f"{base['ops']:.1f}" if comparable else "n/a"
        old_peak = f"{base['peak'] / 1024:.1f}" if comparable else "n/a"
        lines.append(
            f"| {row['backend']} | {row['scenario']} | {row['policy']} | {old_ops} | "
            f"{row['ops']:.1f} | {ratio} | {old_peak} | {row['peak'] / 1024:.1f} |"
        )
    lines += ["", "Strict rejection of non-finite values: verified on both candidate backends.",
              "No hard throughput threshold: runner variance must be considered when reviewing results.", ""]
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
