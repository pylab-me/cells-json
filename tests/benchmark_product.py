"""Product benchmark: default cells.json, stdlib, raw and text orjson.
Benchmark-only; measure supported equivalent semantics, not merely raw byte speed.
"""
import argparse
import gc
import io
import json
import math
import platform
import statistics
import timeit
import tracemalloc
from dataclasses import asdict, dataclass, is_dataclass
from datetime import datetime, date, time
from decimal import Decimal
from enum import Enum
from pathlib import Path
from uuid import UUID

import numpy as np
import orjson
from cells import json as cells

try:
    import pandas as pd
except ImportError:
    pd = None

OPTION = orjson.OPT_NON_STR_KEYS | orjson.OPT_SERIALIZE_NUMPY | getattr(orjson, "OPT_SERIALIZE_DATETIME", 0)


class Kind(Enum):
    READY = "ready"


@dataclass
class Record:
    id: int
    label: str


class Custom:
    def __init__(self, i):
        self.i = i

    def to_dict(self):
        return {"id": self.i, "source": "custom"}


def reference_default(obj):
    """Independent equivalent type conversion for this dataset, not a generic serializer."""
    if isinstance(obj, Decimal):
        return float(obj)
    if isinstance(obj, (datetime, date, time)):
        return obj.isoformat()
    if isinstance(obj, UUID):
        return str(obj)
    if isinstance(obj, Enum):
        return obj.value
    if isinstance(obj, Path):
        return obj.as_posix()
    if isinstance(obj, set):
        return list(obj)
    if isinstance(obj, np.ndarray):
        return obj.tolist()
    if isinstance(obj, np.generic):
        return obj.item()
    if pd is not None and isinstance(obj, pd.DataFrame):
        return obj.to_dict("records")
    if is_dataclass(obj):
        return asdict(obj)
    if isinstance(obj, Custom):
        return obj.to_dict()
    raise TypeError(type(obj).__name__)


def dataset():
    return {
        "small_api": ({"id": 42, "ok": True, "items": ["a", "b", None], "value": 12.5}, 2000),
        "ascii_records": ([{"id": i, "label": "sample", "value": i / 10, "ok": i % 2 == 0} for i in range(500)], 100),
        "unicode_records": ([{"id": i, "label": "中文測試", "description": "广州🌏 — café / \\ \"", "value": i / 10} for i in range(500)], 60),
        "unicode_long": ({"description": "中文🌏 café \"quoted\" \\ line\n" * 2000}, 30),
        "large_numeric": ({"values": [i / 10 for i in range(20000)]}, 10),
        "native_types": ([{"id": UUID(int=i), "when": datetime(2026, 1, 1, 12, 30), "record": Record(i, "sample"), "kind": Kind.READY} for i in range(200)], 60),
        "extended_types": ([{"amount": Decimal("12.30"), "path": Path("data/file"), "tags": {1, 2, 3}, "custom": Custom(i), "record": Record(i, "sample")} for i in range(200)], 60),
        "numpy": ({"matrix": np.arange(2000, dtype=np.float64).reshape(100, 20)}, 60),
        "non_finite": ({"values": [float("nan"), float("inf"), -float("inf"), 1.25, None] * 300}, 200),
        **({"pandas": ({"frame": pd.DataFrame({"id": range(200), "value": [i / 10 for i in range(200)], "label": ["中文"] * 200})}, 30)} if pd is not None else {}),
    }


def measure(funcs, number):
    # Each competitor is warmed, then measured in rotating order on the same runner.
    # Median and observed min/max are reported; not a significance test.
    names = list(funcs)
    samples = {name: [] for name in names}
    for fn in funcs.values():
        fn()
    for i in range(5):
        order = names[i % len(names):] + names[:i % len(names)]
        if i % 2:
            order.reverse()
        for name in order:
            gc.collect()
            samples[name].append(number / timeit.timeit(funcs[name], number=number))
    result = {}
    for name, fn in funcs.items():
        gc.collect()
        tracemalloc.start()
        try:
            fn()
            peak = tracemalloc.get_traced_memory()[1] / 1024
        finally:
            tracemalloc.stop()
        result[name] = (statistics.median(samples[name]), min(samples[name]), max(samples[name]), peak)
    return result


def emit(section, case, funcs, number, expected, *, output=False, ascii_required=()):
    valid = {}
    for name, fn in funcs.items():
        try:
            actual = fn()
            if output:
                assert isinstance(actual, (str, bytes)), type(actual)
                assert json.loads(actual) == expected
                if name in ascii_required:
                    assert actual.isascii(), "ensure_ascii contract violated"
            else:
                assert actual == expected
            valid[name] = fn
        except (TypeError, ValueError, AssertionError, cells.JSONEncodeError, cells.JSONDecodeError) as exc:
            print(f"UNSUPPORTED | {section} | {case} | {name} | {type(exc).__name__}: {str(exc)[:100]}", flush=True)
    if not valid:
        return
    measured = measure(valid, number)
    for name, (median, low, high, peak) in measured.items():
        print(f"| {section} | {case} | {name} | {median:.1f} | {1e6/median:.2f} | {low:.1f}–{high:.1f} | {peak:.1f} |", flush=True)


def run(label):
    assert cells.HAS_ORJSON if hasattr(cells, "HAS_ORJSON") else True
    from cells.json import adapter
    assert adapter.HAS_ORJSON, "Default API must have orjson installed"
    print(f"## {label} — cells-json {cells.__VERSION__}")
    print(f"Python {platform.python_version()}; orjson {orjson.__version__}; NumPy {np.__version__}; pandas {getattr(pd, '__version__', 'unavailable')}; {platform.platform()}")
    print("Default calls have no backend or output flags. Raw orjson bytes and UTF-8 str are separate. UTF-8 orjson does not implement ensure_ascii=True: semantic decoded comparison only, not lexical equivalence. Native stdlib is excluded for non-finite/null because its policy differs. Independent reference_default is limited to the tested types; shared serializer callback isolates adapter overhead. 5 rotated timing repeats, median ops/s and observed range; traced Python peak, not full RSS.")
    print("| API | Workload | Implementation | Median ops/s | us/op | Observed ops/s range | Peak KiB |")
    print("|---|---|---|---:|---:|---:|---:|")
    serializer = cells.UniversalSerializer()
    extended = {"native_types", "extended_types", "numpy", "pandas"}
    for case, (payload, number) in dataset().items():
        use_default = case in extended
        kwargs = {"default": reference_default} if use_default else {}
        or_kwargs = {"option": OPTION, **kwargs}
        expected = json.loads(orjson.dumps(payload, **or_kwargs))
        funcs = {
            "cells_default_str": lambda: cells.dumps(payload),
            "cells_utf8_str": lambda: cells.dumps(payload, ensure_ascii=False),
            "cells_raw_bytes": lambda: cells.dumps(payload, ensure_ascii=False, ensure_str=False),
            "orjson_raw_bytes": lambda: orjson.dumps(payload, **or_kwargs),
            "orjson_utf8_str": lambda: orjson.dumps(payload, **or_kwargs).decode("utf-8"),
        }
        if use_default:
            funcs["orjson_shared_callback_str"] = lambda: orjson.dumps(payload, option=OPTION, default=serializer.default).decode("utf-8")
        if case != "non_finite":
            funcs["stdlib_default_str"] = lambda: json.dumps(payload, **kwargs)
            funcs["stdlib_utf8_str"] = lambda: json.dumps(payload, ensure_ascii=False, **kwargs)
        emit("dumps", case, funcs, number, expected, output=True,
             ascii_required=("cells_default_str", "stdlib_default_str"))

        # All decoders receive identical source representations, not their own encoder output.
        raw = orjson.dumps(payload, **or_kwargs)
        for kind, encoded in (("str", raw.decode("utf-8")), ("bytes", raw), ("bytearray", bytearray(raw))):
            emit("loads", case + "/" + kind, {
                "cells_default": lambda: cells.loads(encoded),
                "orjson_native": lambda: orjson.loads(encoded),
                "stdlib_native": lambda: json.loads(encoded),
            }, number, expected)

        # Actual public text stream API, not UniversalSerializer.dump.
        if case in ("small_api", "unicode_records", "large_numeric"):
            def cells_dump():
                stream = io.StringIO()
                cells.dump(payload, stream)
                return stream.getvalue()

            def native_dump():
                stream = io.StringIO()
                json.dump(payload, stream, **kwargs)
                return stream.getvalue()

            def orjson_dump():
                stream = io.StringIO()
                stream.write(orjson.dumps(payload, **or_kwargs).decode("utf-8"))
                return stream.getvalue()

            emit("dump", case, {"cells_default": cells_dump, "stdlib_native": native_dump,
                  "orjson_text_stream": orjson_dump}, number, expected, output=True,
                 ascii_required=("cells_default", "stdlib_native"))
            text = raw.decode("utf-8")
            emit("load", case, {
                "cells_default": lambda: cells.load(io.StringIO(text)),
                "stdlib_native": lambda: json.load(io.StringIO(text)),
                "orjson_text_stream": lambda: orjson.loads(io.StringIO(text).read()),
            }, number, expected)

    # Capability probes are separate from throughput: report unsupported or differing outputs.
    data = {"z": 1, "a": "中文"}
    encode_cases = (
        ("indent_4", data, {"indent": 4}),
        ("separators", data, {"separators": (", ", ": ")}),
        ("sort_keys", data, {"sort_keys": True}),
        ("skipkeys", {object(): 2, "ok": 1}, {"skipkeys": True}),
        ("allow_nan_true", {"v": float("nan")}, {"allow_nan": True}),
        ("custom_encoder", {"a": 1}, {"cls": type("CustomEncoder", (json.JSONEncoder,), {})}),
    )
    print("### Stdlib compatibility probes (default backend)")
    for name, payload, kw in encode_cases:
        expected = json.dumps(payload, **kw)
        try:
            value = cells.dumps(payload, **kw)
            equivalent = (value == expected if name in ("indent_4", "separators", "allow_nan_true") else json.loads(value) == json.loads(expected))
            print(f"COMPAT | dumps | {name} | {'equivalent' if equivalent else 'different'}")
        except Exception as exc:
            print(f"COMPAT | dumps | {name} | unsupported: {type(exc).__name__}")
    for name, source, kw in (
        ("parse_float", '{"v": 1.25}', {"parse_float": Decimal}),
        ("parse_int", '{"v": 1}', {"parse_int": str}),
        ("object_hook", '{"v": 1}', {"object_hook": lambda x: list(x.items())}),
        ("object_pairs_hook", '{"v": 1, "v": 2}', {"object_pairs_hook": list}),
        ("parse_constant", '{"v": NaN}', {"parse_constant": lambda x: x}),
    ):
        expected = json.loads(source, **kw)
        try:
            value = cells.loads(source, **kw)
            # Decimal compares equal to some floats: check actual types too.
            match = type(value) is type(expected) and value == expected
            if isinstance(expected, dict):
                match = match and all(type(value[k]) is type(v) for k, v in expected.items())
            print(f"COMPAT | loads | {name} | {'equivalent' if match else 'different'}")
        except Exception as exc:
            print(f"COMPAT | loads | {name} | unsupported: {type(exc).__name__}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--label", required=True)
    run(parser.parse_args().label)
