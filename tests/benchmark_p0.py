"""Benchmark independent P0 candidates against the same control in one process."""
import argparse
import importlib.util
import json
import platform
import random
import sys
from pathlib import Path

import orjson

from benchmark_product import OPTION, dataset, measure, reference_default


def load_checkout(name, checkout):
    directory = Path(checkout) / "cells" / "json"
    spec = importlib.util.spec_from_file_location(
        "_bench_" + name, directory / "__init__.py",
        submodule_search_locations=[str(directory)],
    )
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    assert module.adapter.HAS_ORJSON
    return module


def report(api, case, funcs, number):
    for name, (median, low, high, peak) in measure(funcs, number).items():
        print(f"| {api} | {case} | {name} | {median:.1f} | {1e6/median:.2f} | {low:.1f}–{high:.1f} | {peak:.1f} |", flush=True)


def verify_escaping(control, unicode):
    # Test the helper's exact output, including syntax already escaped by orjson.
    examples = [
        "", r'{"quoted":"\"\\\n\u00e9"}',
        "中文🌏 café\u007f", "\ud800\udfff", "\x00\n\t",
        orjson.dumps({"中文🌏": ["\\", '"', "\n", "\x7f", "é"]}).decode(),
    ]
    rng = random.Random(20261201)
    examples += ["".join(chr(rng.randrange(0x110000)) for _ in range(100))
                 for _ in range(200)]
    for source in examples:
        assert unicode.adapter._ensure_ascii_json_text(source) == control.adapter._ensure_ascii_json_text(source)
    print("PASS | exact ASCII helper equivalence (206 cases)", flush=True)


def collision_probe(modules):
    # Multiple null keys in separate objects are not a collision.
    benign = [{"null": 1}, {None: 2}, {"text": '"null":'}]
    for name in ("control", "unicode", "fast", "ablation", "collision", "combined"):
        mod = modules[name]
        assert json.loads(mod.dumps(benign)) == [{"null": 1}, {"null": 2}, {"text": '"null":'}]
        for payload, callback in (
            ({None: 1, "null": 2}, None),
            ({"nested": [{float("nan"): 1, float("inf"): 2}]}, None),
            (object(), lambda _: {None: 1, "null": 2}),
            ({"null": 1, "nested": [{"null": 2}], None: 3}, None),
            ({"x\"null": 0, "nested": [{None: 1, "null": 2}]}, None),
        ):
            calls = []
            def wrapped(obj):
                calls.append(obj)
                return callback(obj)
            options = {"default": wrapped} if callback else {}
            for extra in ({}, {"indent": 2}, {"ensure_str": False}):
                calls.clear()
                try:
                    result = mod.dumps(payload, **options, **extra)
                except mod.JSONEncodeError as exc:
                    assert name != "ablation" and "collision" in str(exc), (name, exc)
                else:
                    assert name == "ablation", (name, result)
                    assert json.loads(result) is not None
                if callback:
                    assert len(calls) == 1
    print("PASS | production candidates reject collisions; ablation intentionally accepts them (not eligible for PR)", flush=True)


def run(checkouts):
    modules = {name: load_checkout(name, path) for name, path in checkouts}
    assert set(modules) == {"historical", "control", "unicode", "fast", "ablation", "collision", "combined"}
    verify_escaping(modules["control"], modules["unicode"])
    verify_escaping(modules["control"], modules["combined"])
    collision_probe(modules)
    print(f"Python {platform.python_version()}; orjson {orjson.__version__}; {platform.platform()}")
    print("Five rotated timing repeats; same process, input and output mode. Peak is Python-traced allocation, not RSS. Native orjson UTF-8 is not ASCII-escaped. Ablation has weaker collision semantics and cannot be promoted.")
    print("| API | Workload | Implementation | Median ops/s | us/op | Observed ops/s range | Peak KiB |")
    print("|---|---|---|---:|---:|---:|---:|")
    workloads = dataset()
    workloads.update({
        "null_keys_separate": ([{None: i, "value": i} for i in range(200)], 100),
        "quoted_null_tokens": ({"text": '"null": and \\' * 2000}, 100),
        "numeric_tail": ({"null": 1, "values": list(range(20000))}, 30),
        "many_null_values": (["null"] * 20000, 30),
        "null_keys_not_first": ([{"value": i, None: i} for i in range(200)], 100),
    })
    for case, (payload, number) in workloads.items():
        native_kwargs = {"option": OPTION, "default": reference_default}
        raw = orjson.dumps(payload, **native_kwargs)
        expected = json.loads(raw)
        for mode, opts in (
            ("ascii_str", {}),
            ("utf8_str", {"ensure_ascii": False}),
            ("utf8_bytes", {"ensure_ascii": False, "ensure_str": False}),
            ("ascii_bytes", {"ensure_str": False}),
        ):
            funcs = {name: (lambda mod=mod: mod.dumps(payload, **opts))
                     for name, mod in modules.items()}
            baseline = funcs["control"]()
            assert json.loads(baseline) == expected, case
            assert isinstance(baseline, bytes if mode.endswith("bytes") else str)
            if mode.startswith("ascii"):
                assert baseline.isascii()
            for name in ("unicode", "fast", "ablation", "collision", "combined"):
                actual = funcs[name]()
                assert type(actual) is type(baseline) and actual == baseline, (case, mode, name)
            try:
                actual = funcs["historical"]()
                assert type(actual) is type(baseline) and json.loads(actual) == expected
                if mode.startswith("ascii"):
                    assert actual.isascii()
            except Exception as exc:
                print(f"NOT COMPARABLE | {case} | {mode} | historical | {exc}")
                funcs.pop("historical")
            if mode.startswith("utf8"):
                funcs["orjson_native"] = (lambda: orjson.dumps(payload, **native_kwargs)
                    if mode.endswith("bytes") else orjson.dumps(payload, **native_kwargs).decode())
            if mode.endswith("str") and case not in ("non_finite",):
                def stdlib():
                    return json.dumps(payload, ensure_ascii=mode.startswith("ascii"), default=reference_default)
                try:
                    if json.loads(stdlib()) == expected:
                        funcs["stdlib_native"] = stdlib
                except (TypeError, ValueError):
                    pass
            report("dumps/" + mode, case, funcs, number)
        if case in ("small_api", "ascii_records", "unicode_long", "large_numeric"):
            for kind, source in (("str", raw.decode()), ("bytes", raw), ("bytearray", bytearray(raw))):
                funcs = {name: (lambda mod=mod: mod.loads(source))
                         for name, mod in modules.items() if name in ("historical", "control", "fast", "combined")}
                funcs.update(orjson_native=lambda: orjson.loads(source),
                             stdlib_native=lambda: json.loads(source))
                for name, fn in funcs.items():
                    assert fn() == expected, (case, kind, name)
                report("loads/" + kind, case, funcs, number)
    print("PASS | candidate outputs match control for every timed mode", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--checkout", nargs=2, action="append", required=True)
    run(parser.parse_args().checkout)
