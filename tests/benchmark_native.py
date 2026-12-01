"""Native backend overhead; benchmark branch only / 原生后端开销，仅用于基准测试。"""

import argparse
import gc
import inspect
import io
import json
import platform
import statistics
import timeit
import tracemalloc
from decimal import Decimal

import orjson
from cells import json as cells_json


class Sink:
    def write(self, chunk):
        return len(chunk)


def measure(native, wrapper, number):
    """Alternate execution order, then measure Python-traced peak allocation."""
    samples = [[], []]
    funcs = [native, wrapper]
    for i in range(5):
        for j in ((0, 1) if i % 2 == 0 else (1, 0)):
            if funcs[j] is not None:
                gc.collect()
                samples[j].append(number / timeit.timeit(funcs[j], number=number))
    peaks = []
    for fn in funcs:
        if fn is None:
            peaks.append(None)
            continue
        gc.collect()
        tracemalloc.start()
        try:
            fn()
            peaks.append(tracemalloc.get_traced_memory()[1] / 1024)
        finally:
            tracemalloc.stop()
    return [statistics.median(x) if x else None for x in samples], peaks


def fmt(value):
    return "n/a" if value is None else f"{value:.1f}"


def report(label):
    supports = "non_finite" in inspect.signature(cells_json.UniversalSerializer).parameters
    data = {
        "finite": ({"values": [i / 10 for i in range(2000)]}, None),
        "mixed": ([{"id": i, "amount": Decimal("12.30"), "label": "中文"} for i in range(500)], float),
        "mixed_builtin": ([{"id": i, "amount": Decimal("12.30"), "label": "中文"} for i in range(500)], float),
        "non_finite": ({"values": [float("nan"), float("inf"), -float("inf")] * 500}, None),
        "large": ({"values": [i / 10 for i in range(20000)]}, None),
    }
    print(f"\n## {label} — cells-json {cells_json.__VERSION__}")
    print(f"Python {platform.python_version()}; orjson {orjson.__version__}; {platform.platform()}")
    print("Same input/options/output type. mixed uses explicit float callback; mixed_builtin uses wrapper built-in Decimal conversion against native default=float.")
    print("5 alternating paired timing repeats; 100 calls (10 large/stream); Python-traced memory only.")
    print("Strict finite: native json allow_nan=False. orjson has no native strict rejection; stdlib has no native null normalization for raw non-finite inputs. Inapplicable native comparisons are n/a.")
    print("\n| Backend | Workload | Policy | Native ops/s | Wrapper ops/s | Wrapper/native | Native KiB | Wrapper KiB |")
    print("|---|---|---|---:|---:|---:|---:|---:|")

    def row(backend, scenario, policy, native, wrapper, number):
        ops, peaks = measure(native, wrapper, number)
        ratio = f"{ops[1] / ops[0]:.3f}x" if ops[0] is not None else "n/a"
        print(f"| {backend} | {scenario} | {policy} | {fmt(ops[0])} | {fmt(ops[1])} | {ratio} | {fmt(peaks[0])} | {fmt(peaks[1])} |")

    option = orjson.OPT_NON_STR_KEYS | orjson.OPT_SERIALIZE_NUMPY | getattr(orjson, "OPT_SERIALIZE_DATETIME", 0)
    for backend in ("json", "orjson"):
        for name, (payload, callback) in data.items():
            for policy in ("null", "error"):
                if policy == "error" and (not supports or name == "non_finite"):
                    continue
                opts = {"backend": backend, "ensure_ascii": False, "separators": (",", ":")}
                if callback is not None and name != "mixed_builtin":
                    opts["default"] = callback
                if backend == "orjson":
                    opts["ensure_str"] = False
                if supports:
                    opts["non_finite"] = policy
                def wrapper():
                    return cells_json.dumps(payload, **opts)

                if backend == "json":
                    def native():
                        return json.dumps(payload, default=callback, ensure_ascii=False,
                                          separators=(",", ":"), allow_nan=policy != "error")
                else:
                    def native():
                        return orjson.dumps(payload, default=callback, option=option)

                actual = wrapper()
                expected_type = str if backend == "json" else bytes
                assert type(actual) is expected_type, (backend, type(actual))
                if name == "non_finite":
                    expected = {"values": [None] * 1500}
                    if json.loads(actual) != expected:
                        print(f"| {backend} | {name} | {policy} (different semantics) | n/a | n/a | n/a | n/a | n/a |")
                        continue
                    if backend == "json":
                        native = None
                if backend == "orjson" and policy == "error":
                    native = None
                if native is not None:
                    reference = native()
                    assert type(reference) is type(actual)
                    assert json.loads(reference) == json.loads(actual), (backend, name, policy)
                row(backend, name, policy, native, wrapper, 10 if name == "large" else 100)

    payload = data["large"][0]
    for policy in ("null", "error"):
        if policy == "error" and not supports:
            continue
        serializer = cells_json.UniversalSerializer(**({"non_finite": policy} if supports else {}))
        opts = {"ensure_ascii": False, "separators": (",", ":")}
        def native():
            json.dump(payload, Sink(), allow_nan=policy != "error", **opts)
        def wrapper():
            serializer.dump(payload, Sink(), **opts)
        a, b = io.StringIO(), io.StringIO()
        json.dump(payload, a, allow_nan=policy != "error", **opts)
        serializer.dump(payload, b, **opts)
        assert a.getvalue() == b.getvalue()
        row("json", "stream_large", policy, native, wrapper, 10)

    print("\n### allow_nan=True — stdlib native semantics")
    print("Prior explicit stdlib is the comparable control; prior orjson rejection is not a timing baseline.")
    print("| Backend | Workload | Policy | Native ops/s | Wrapper ops/s | Wrapper/native | Native KiB | Wrapper KiB |")
    print("|---|---|---|---:|---:|---:|---:|---:|")
    for name, (payload, callback) in data.items():
        for backend in ("json", "orjson", "auto"):
            # Earlier control did not support fallback. Never time an error as successful encoding.
            if label.startswith("control") and backend != "json":
                continue
            for as_bytes in ((False, True) if backend == "orjson" else (False,)):
                opts = dict(backend=backend, allow_nan=True, ensure_ascii=False,
                            separators=(",", ":"), ensure_str=not as_bytes)
                if callback is not None and name != "mixed_builtin":
                    opts["default"] = callback

                def native():
                    output = json.dumps(payload, default=callback, allow_nan=True,
                                        ensure_ascii=False, separators=(",", ":"))
                    return output.encode("utf-8") if as_bytes else output

                def wrapper():
                    return cells_json.dumps(payload, **opts)

                assert wrapper() == native(), (backend, name, as_bytes)
                row(backend, name, "allow_nan=True/bytes" if as_bytes else "allow_nan=True/str",
                    native, wrapper, 10 if name == "large" else 100)

    print("\n### Strict rejection (separate failure workload)")
    if supports:
        payload = {"values": [1.0, float("nan")]}
        def reject_native():
            try:
                json.dumps(payload, allow_nan=False)
            except ValueError:
                return
            raise AssertionError("native accepted non-finite")
        def reject_wrapper():
            try:
                cells_json.dumps(payload, backend="json", non_finite="error")
            except cells_json.JSONEncodeError:
                return
            raise AssertionError("wrapper accepted non-finite")
        ops, peaks = measure(reject_native, reject_wrapper, 1000)
        print(f"Native rejection: {ops[0]:.1f} ops/s; wrapper rejection with diagnostics: {ops[1]:.1f} ops/s. Different diagnostics; not an equivalence ratio.")
        print(f"Python-traced peak: {peaks[0]:.1f} / {peaks[1]:.1f} KiB.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--label", required=True)
    report(parser.parse_args().label)
