"""Non-finite float policy: one semantics on both backends. / 非有限浮点策略：统一两个后端的语义。

Policy "null" (default) encodes inf/nan as null; policy "error" raises
JSONEncodeError naming the value path. The policy applies to values created
by type conversion (Decimal, to_dict(), ...) and to float dict keys, not
just to raw floats in the input tree.

默认 null 策略将非有限值归一化；error 策略报告值路径。测试覆盖原始浮点值、
类型转换产生的非有限值以及浮点字典键，并验证回调与循环引用等兼容行为。
"""

import io
import json as stdlib_json
import math
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

import pytest

from cells.json import (
    JSONAdapter,
    JSONEncodeError,
    UniversalSerializer,
    dump,
    dumps,
    safe_json_dumps,
)


INF = float("inf")
NAN = float("nan")

BACKENDS = ["auto", "json", "orjson"]


@pytest.mark.parametrize("backend", BACKENDS)
def test_null_policy_values(backend):
    assert dumps({"a": INF, "b": NAN, "c": -INF}, backend=backend, ensure_ascii=True) is not None
    out = dumps({"a": INF, "b": NAN}, backend=backend)
    assert "Infinity" not in out and "NaN" not in out
    assert '"a":null' in out.replace(" ", "") or '"a": null' in out


@pytest.mark.parametrize("backend", BACKENDS)
def test_null_policy_converted_values(backend):
    out = dumps({"d": Decimal("NaN"), "e": Decimal("Infinity")}, backend=backend)
    assert "NaN" not in out and "Infinity" not in out


@pytest.mark.parametrize("backend", BACKENDS)
def test_error_policy_values_with_path(backend):
    with pytest.raises(JSONEncodeError) as excinfo:
        dumps({"a": {"b": [1, NAN]}}, backend=backend, non_finite="error")
    assert "$.a.b[1]" in str(excinfo.value)


@pytest.mark.parametrize("backend", BACKENDS)
def test_error_policy_converted_values(backend):
    with pytest.raises(JSONEncodeError):
        dumps({"d": Decimal("NaN")}, backend=backend, non_finite="error")

    class WithDict:
        def to_dict(self):
            return {"v": INF}

    with pytest.raises(JSONEncodeError) as excinfo:
        dumps({"o": WithDict()}, backend=backend, non_finite="error")
    assert "$.o.v" in str(excinfo.value)


@pytest.mark.parametrize("backend", BACKENDS)
def test_error_policy_float_key(backend):
    with pytest.raises(JSONEncodeError):
        dumps({INF: 1}, backend=backend, non_finite="error")


def test_null_policy_float_keys_do_not_raise():
    out = dumps({NAN: 1})
    assert '"null"' in out


@pytest.mark.parametrize("backend", BACKENDS)
def test_finite_payload_unchanged(backend):
    out = dumps({"a": 1.5, "b": [1, 2.5], "t": True, "n": None}, backend=backend)
    assert "1.5" in out and "2.5" in out


def test_key_types_preserved_in_error_mode():
    out = dumps({True: 1, 2: "x"}, non_finite="error")
    assert '"true"' in out and '"2"' in out


@pytest.mark.parametrize("backend", BACKENDS)
def test_allow_nan_compatibility(backend):
    assert stdlib_json.loads(dumps(NAN, backend=backend)) is None
    with pytest.raises(JSONEncodeError):
        dumps(NAN, backend=backend, allow_nan=False)
    assert math.isnan(stdlib_json.loads(dumps(NAN, backend=backend, allow_nan=True)))
    assert dumps(NAN, backend=backend, allow_nan=True, non_finite="null") == "null"
    with pytest.raises(JSONEncodeError):
        JSONAdapter(backend=backend).dumps(NAN, allow_nan=False)
    assert JSONAdapter(backend=backend, non_finite="error").dumps(NAN, non_finite="null") == "null"


def test_adapter_and_serializer_entry_points():
    with pytest.raises(JSONEncodeError):
        JSONAdapter(non_finite="error").dumps({"x": INF})
    with pytest.raises(JSONEncodeError):
        UniversalSerializer(non_finite="error").dumps({"x": INF})
    with pytest.raises(JSONEncodeError):
        safe_json_dumps({"x": INF}, non_finite="error")
    assert safe_json_dumps({"x": INF}) == '{"x": null}'


def test_invalid_policy_rejected():
    with pytest.raises(ValueError):
        UniversalSerializer(non_finite="bogus")
    with pytest.raises(ValueError):
        dumps({"a": 1}, non_finite="bogus")


def test_dump_to_stream():
    buffer = io.StringIO()
    dump({"a": INF}, buffer)
    assert "Infinity" not in buffer.getvalue()
    with pytest.raises(JSONEncodeError):
        dump({"a": INF}, io.StringIO(), non_finite="error")


def test_circular_still_reported():
    data = {}
    data["self"] = data
    with pytest.raises(JSONEncodeError):
        dumps(data, non_finite="error")
    with pytest.raises(JSONEncodeError):
        dumps(data)


def test_mixed_types_still_convert():
    out = dumps({"when": datetime(2026, 1, 1), "amt": Decimal("1.5")}, non_finite="error")
    assert "2026-01-01" in out and "1.5" in out


@pytest.mark.parametrize("backend", BACKENDS)
@pytest.mark.parametrize("policy", ["null", "error"])
def test_default_takes_precedence(backend, policy):
    assert dumps(Decimal("1.20"), default=str, backend=backend, non_finite=policy) == '"1.20"'
    assert dumps({1, 2}, default=lambda _: "set", backend=backend, non_finite=policy) == '"set"'
    assert stdlib_json.loads(
        dumps(object(), default=lambda _: {"nested": 2}, backend=backend, non_finite=policy)
    ) == {"nested": 2}


@pytest.mark.parametrize("backend", BACKENDS)
def test_default_produced_non_finite_path(backend):
    def callback(_):
        return {"value": NAN}

    with pytest.raises(JSONEncodeError, match=r"\$\.obj\.value"):
        dumps({"obj": object()}, default=callback, backend=backend, non_finite="error")
    assert stdlib_json.loads(dumps({"obj": object()}, default=callback, backend=backend)) == {
        "obj": {"value": None}
    }


@pytest.mark.parametrize("backend", BACKENDS)
def test_null_key_collision_is_not_silent(backend):
    for data in ({NAN: "a", None: "b", INF: "c"}, {NAN: "a", "null": "b"}):
        with pytest.raises(JSONEncodeError, match="collision"):
            dumps(data, backend=backend)
    assert stdlib_json.loads(dumps({NAN: "a"}, backend=backend)) == {"null": "a"}
    assert stdlib_json.loads(dumps([{"null": 1}, {"null": 2}], backend=backend)) == [
        {"null": 1},
        {"null": 2},
    ]


def test_recursive_non_finite_key_policy():
    assert stdlib_json.loads(safe_json_dumps({NAN: 1})) == {"null": 1}
    with pytest.raises(JSONEncodeError, match="dict key"):
        safe_json_dumps({NAN: 1}, non_finite="error")
    with pytest.raises(JSONEncodeError, match="collision"):
        safe_json_dumps({NAN: 1, "null": 2})


@pytest.mark.parametrize("backend", BACKENDS)
def test_skipkeys_before_value_policy(backend):
    assert stdlib_json.loads(
        dumps({(1, 2): NAN, "ok": 1}, backend=backend, skipkeys=True, non_finite="error")
    ) == {"ok": 1}


def test_custom_encoder_preserves_default_dispatch():
    class ComplexEncoder(stdlib_json.JSONEncoder):
        def default(self, obj):
            if isinstance(obj, complex):
                return [obj.real, obj.imag]
            return super().default(obj)

    assert stdlib_json.loads(dumps(1 + 2j, backend="json", cls=ComplexEncoder)) == [1, 2]
    assert stdlib_json.loads(dumps(complex(1, NAN), backend="json", cls=ComplexEncoder)) == [
        1,
        None,
    ]
    with pytest.raises(JSONEncodeError, match=r"\$\[1\]"):
        dumps(complex(1, NAN), backend="json", cls=ComplexEncoder, non_finite="error")
    assert dumps(1 + 2j, backend="json", cls=ComplexEncoder, default=str) == '"(1+2j)"'


@pytest.mark.parametrize("backend", BACKENDS)
@pytest.mark.parametrize("policy", ["null", "error"])
def test_custom_object_cycles(backend, policy):
    class Node:
        def to_dict(self):
            return {"self": self}

    with pytest.raises(JSONEncodeError):
        dumps(Node(), backend=backend, non_finite=policy)


def test_native_orjson_options_and_types_preserved():
    import orjson

    @dataclass
    class Payload:
        value: float

    assert dumps(Payload(1.5), backend="orjson", non_finite="error") == '{"value":1.5}'
    with pytest.raises(JSONEncodeError, match=r"\$\.value"):
        dumps(Payload(NAN), backend="orjson", non_finite="error")
    assert (
        dumps(
            Payload(NAN),
            backend="orjson",
            non_finite="error",
            option=orjson.OPT_PASSTHROUGH_DATACLASS,
            default=lambda _: "custom",
        )
        == '"custom"'
    )
    assert (
        dumps(
            {"when": datetime(2026, 1, 1)},
            backend="orjson",
            option=orjson.OPT_NAIVE_UTC,
            non_finite="error",
        )
        == '{"when":"2026-01-01T00:00:00+00:00"}'
    )


def test_native_numpy_policy():
    np = pytest.importorskip("numpy")
    import orjson

    data = np.array([0.1, 0.2], dtype=np.float32)
    expected = orjson.dumps(data, option=orjson.OPT_SERIALIZE_NUMPY)
    assert dumps(data, ensure_str=False, non_finite="error") == expected
    with pytest.raises(JSONEncodeError, match=r"\$\[0\]\[1\]"):
        dumps(np.array([[1.0, NAN]], dtype=np.float32), non_finite="error")


def test_serializer_compatibility_and_reentrant_default():
    serializer = UniversalSerializer(default=lambda _: "constructor")
    assert (
        serializer.dumps(object(), default=lambda _: serializer.dumps(object()))
        == '"\\"constructor\\""'
    )
    assert serializer.dumps(object()) == '"constructor"'
    assert math.isnan(stdlib_json.loads(serializer.dumps(NAN, allow_nan=True)))
    assert math.isnan(stdlib_json.loads(safe_json_dumps(NAN, allow_nan=True)))
    with pytest.raises(JSONEncodeError):
        safe_json_dumps(NAN, allow_nan=False)
    buffer = io.StringIO()
    serializer.dump(NAN, buffer, allow_nan=True)
    assert buffer.getvalue() == "NaN"


def test_decoder_policy_is_not_changed():
    assert math.isnan(stdlib_json.loads("NaN"))
    from cells.json import JSONDecodeError, loads

    assert math.isnan(loads("NaN", backend="json"))
    with pytest.raises(JSONDecodeError):
        loads("NaN", backend="orjson")


def test_encode_is_conversion_not_encoding_policy():
    serializer = UniversalSerializer(non_finite="error")
    converted = serializer.encode({"n": NAN, INF: Decimal("1.2")})
    assert math.isnan(converted["n"])
    assert converted["inf"] == 1.2
    with pytest.raises(JSONEncodeError):
        serializer.dumps({"n": NAN}, recursive=True)


def test_serializer_dump_streams_encoder_chunks():
    class ChunkWriter:
        def __init__(self):
            self.chunks = []

        def write(self, chunk):
            self.chunks.append(chunk)

    writer = ChunkWriter()
    serializer = UniversalSerializer()
    payload = {"items": [1, NAN, 3]}
    serializer.dump(payload, writer)
    assert len(writer.chunks) > 1
    assert "".join(writer.chunks) == serializer.dumps(payload)


@pytest.mark.parametrize("backend", BACKENDS)
def test_float_subclass_non_finite(backend):
    class Float(float):
        pass

    with pytest.raises(JSONEncodeError):
        dumps(Float("nan"), backend=backend, non_finite="error")


@pytest.mark.parametrize("backend", BACKENDS)
def test_optimized_sequence_preserves_input_and_callback(backend):
    calls = []

    class Custom:
        pass

    marker = Custom()

    def convert(value):
        calls.append(value)
        return {"value": 2}

    data = [1.0, 2, "text", None, NAN, marker, (3.0, 4)]
    output = dumps(data, backend=backend, default=convert)
    assert stdlib_json.loads(output) == [1.0, 2, "text", None, None, {"value": 2}, [3.0, 4]]
    assert calls == [marker]
    assert math.isnan(data[4])
    assert data[5] is marker
    assert isinstance(data[6], tuple)


def test_orjson_guard_indented_and_callback_collision():
    with pytest.raises(JSONEncodeError, match="collision"):
        dumps({NAN: 1, "null": 2}, backend="orjson", indent=2)
    with pytest.raises(JSONEncodeError, match="collision"):
        dumps(object(), backend="orjson", default=lambda _: {NAN: 1, "null": 2})
    assert stdlib_json.loads(dumps([{"null": 1}, {"null": 2}], backend="orjson", indent=2)) == [
        {"null": 1},
        {"null": 2},
    ]


@pytest.mark.parametrize("backend", BACKENDS)
def test_mapping_copy_preserves_order_and_callback_count(backend):
    """Keep insertion order and call default once. / 保持插入顺序，回调仅执行一次。"""
    marker = object()
    calls = []

    def convert(value):
        calls.append(value)
        return 2

    payload = {"first": 1, "middle": marker, "last": 3}
    encoded = dumps(payload, backend=backend, default=convert)
    assert list(stdlib_json.loads(encoded).items()) == [
        ("first", 1),
        ("middle", 2),
        ("last", 3),
    ]
    assert calls == [marker]
    assert payload["middle"] is marker


@pytest.mark.parametrize("indent", [None, 2])
def test_collision_guard_numeric_tail_and_nested_keys(indent):
    """A numeric tail must not hide a preceding collision. / 数值尾部不得掩盖前面的键冲突。"""
    data = {"nested": {NAN: 1, "null": 2}, "tail": [NAN] * 2000}
    with pytest.raises(JSONEncodeError, match="collision"):
        dumps(data, backend="orjson", indent=indent)
    assert stdlib_json.loads(
        dumps({"null": 1, "tail": [NAN] * 10}, backend="orjson", indent=indent)
    ) == {"null": 1, "tail": [None] * 10}
    assert stdlib_json.loads(
        dumps({"quoted": '"null":', "tail": [NAN]}, backend="orjson", indent=indent)
    ) == {"quoted": '"null":', "tail": [None]}


def test_mapping_copy_preserves_skips_and_normalized_keys():
    """Avoid changing order when a key is skipped or normalized. / 跳过或归一化键时保留顺序。"""
    payload = {"first": Decimal("1.2"), object(): NAN, NAN: 2, "last": 3}
    output = dumps(payload, backend="json", skipkeys=True)
    assert list(stdlib_json.loads(output).items()) == [
        ("first", 1.2),
        ("null", 2),
        ("last", 3),
    ]


# Cross-path acceptance matrix. / 跨后端与入口验收矩阵。
@pytest.mark.parametrize(
    "entry", ["json.dumps", "json.dump", "orjson.dumps", "orjson.dump", "safe"]
)
@pytest.mark.parametrize("policy", ["null", "error", "allow_true", "allow_false"])
@pytest.mark.parametrize(
    "case", ["collision", "float_key", "decimal", "set", "callback", "literal"]
)
def test_non_finite_cross_path_matrix(entry, policy, case):
    calls = []
    marker = object()

    def convert(value):
        calls.append(value)
        return {"v": NAN}

    data, expected = {
        "collision": ({None: 1, "null": 2}, None),
        "float_key": ({NAN: 1}, {"null": 1}),
        "decimal": ({"v": Decimal("NaN")}, {"v": None}),
        "set": ({"v": {NAN}}, {"v": [None]}),
        "callback": (marker, {"v": None}),
        "literal": (
            {"NaN": "Infinity", "-Infinity": "NaN", "v": 'escaped "NaN"'},
            {"NaN": "Infinity", "-Infinity": "NaN", "v": 'escaped "NaN"'},
        ),
    }[case]
    options = {
        "null": {"non_finite": "null"},
        "error": {"non_finite": "error"},
        "allow_true": {"allow_nan": True},
        "allow_false": {"allow_nan": False},
    }[policy]
    if case == "callback":
        options["default"] = convert

    def encode():
        if entry == "safe":
            return safe_json_dumps(data, **options)
        backend, method = entry.split(".")
        if method == "dumps":
            return dumps(data, backend=backend, **options)
        stream = io.StringIO()
        dump(data, stream, backend=backend, **options)
        return stream.getvalue()

    reject = case == "collision" or (case != "literal" and policy in ("error", "allow_false"))
    if reject:
        with pytest.raises(JSONEncodeError):
            encode()
    else:
        result = stdlib_json.loads(encode())
        if policy == "allow_true" and case != "literal":
            if case == "float_key":
                assert result == {"NaN": 1}
            elif case == "set":
                assert math.isnan(result["v"][0])
            else:
                assert math.isnan(result["v"])
        else:
            assert result == expected
    if case == "callback":
        assert calls == [marker]


def test_native_fast_path_special_key_provenance_and_callbacks():
    marker = object()
    calls = []

    def convert(value):
        calls.append(value)
        return {"NaN": "literal", INF: NAN, "nested": ["NaN", NAN]}

    data = {"NaN": 1, NAN: 2, "nested": [marker, {"Infinity": 3, INF: 4}]}
    assert stdlib_json.loads(dumps(data, backend="json", default=convert)) == {
        "NaN": 1,
        "null": 2,
        "nested": [
            {"NaN": "literal", "null": None, "nested": ["NaN", None]},
            {"Infinity": 3, "null": 4},
        ],
    }
    assert calls == [marker]
    assert len(data) == 3


def test_native_fast_path_quoted_tokens_and_nested_collisions():
    data = {"s": 'quote: "NaN", slash: \\ Infinity', "v": [NAN, INF, -INF]}
    for ensure_ascii in (True, False):
        assert stdlib_json.loads(dumps(data, backend="json", ensure_ascii=ensure_ascii)) == {
            "s": data["s"],
            "v": [None, None, None],
        }
    with pytest.raises(JSONEncodeError, match="collision"):
        dumps({"outer": {NAN: 1, None: 2}}, backend="json")


@pytest.mark.parametrize("backend", ["auto", "orjson"])
def test_allow_nan_routes_once_to_stdlib(backend, monkeypatch):
    import orjson

    calls = []

    def fail(*args, **kwargs):
        raise AssertionError("orjson encoder was invoked")

    monkeypatch.setattr(orjson, "dumps", fail)
    marker = object()

    def convert(value):
        calls.append(value)
        return {"value": NAN}

    data = {"raw": INF, "custom": marker, "literal": "NaN"}
    expected = '{"raw":Infinity,"custom":{"value":NaN},"literal":"NaN"}'
    options = {"backend": backend, "allow_nan": True, "default": convert, "separators": (",", ":")}
    assert dumps(data, **options) == expected
    assert dumps(data, ensure_str=False, **options) == expected.encode("utf-8")
    assert calls == [marker, marker]
    for stream in (io.StringIO(), io.BytesIO()):
        dump(data, stream, **options)
        assert stream.getvalue() in (expected, expected.encode("utf-8"))
    assert calls == [marker] * 4
    with pytest.raises(JSONEncodeError, match="option"):
        dumps(data, option=orjson.OPT_NAIVE_UTC, **options)
    assert calls == [marker] * 4


def test_allow_nan_fallback_stdlib_options_and_explicit_policy():
    import orjson

    data = {"z": Decimal("NaN"), "a": "中文"}
    assert dumps(
        data, backend="orjson", allow_nan=True, indent=4, sort_keys=True, ensure_ascii=False
    ) == stdlib_json.dumps(
        data, allow_nan=True, indent=4, sort_keys=True, ensure_ascii=False, default=float
    )
    assert (
        dumps(
            data,
            backend="orjson",
            allow_nan=True,
            non_finite="null",
            option=orjson.OPT_SORT_KEYS,
            ensure_ascii=False,
        )
        == '{"a":"中文","z":null}'
    )
    with pytest.raises(JSONEncodeError):
        dumps(data, backend="orjson", allow_nan=True, non_finite="error")
    # Encoding capability does not change native decoder grammar.
    from cells.json import JSONDecodeError, loads

    encoded = dumps(NAN, backend="orjson", allow_nan=True)
    assert math.isnan(loads(encoded, backend="json"))
    with pytest.raises(JSONDecodeError):
        loads(encoded, backend="orjson")


def test_stdlib_native_strict_callback_once_per_occurrence():
    marker = object()
    calls = []

    def convert(value):
        calls.append(value)
        return {"v": 1.0 if len(calls) == 1 else NAN}

    with pytest.raises(JSONEncodeError, match=r"\$\.second\.v"):
        dumps(
            {"first": marker, "second": marker}, backend="json", non_finite="error", default=convert
        )
    assert calls == [marker, marker]


def test_stdlib_native_strict_only_visits_callback_on_demand():
    marker = object()
    calls = []

    def convert(value):
        calls.append(value)
        return 1.0

    with pytest.raises(JSONEncodeError, match=r"\$\.bad\[1\]"):
        dumps(
            {"bad": [1.0, NAN], "later": marker},
            backend="json",
            non_finite="error",
            default=convert,
        )
    assert calls == []
    assert (
        dumps({"ok": marker}, backend="json", non_finite="error", default=convert) == '{"ok": 1.0}'
    )
    assert calls == [marker]


def test_stdlib_native_strict_does_not_replay_failing_callback():
    marker = object()
    calls = []

    def convert(value):
        calls.append(value)
        raise ValueError("Out of range float values are not JSON compliant: user error")

    with pytest.raises(JSONEncodeError, match="user error"):
        dumps(marker, backend="json", non_finite="error", default=convert)
    assert calls == [marker]


def test_stdlib_native_strict_keeps_collision_guard_and_skipkeys():
    with pytest.raises(JSONEncodeError, match="collision"):
        dumps({None: 1, "null": 2}, backend="json", non_finite="error")
    marker = object()
    calls = []

    def convert(value):
        calls.append(value)
        return 2

    assert (
        dumps(
            {marker: NAN, "ok": marker},
            backend="json",
            skipkeys=True,
            non_finite="error",
            default=convert,
        )
        == '{"ok": 2}'
    )
    assert calls == [marker]


def test_streaming_null_keeps_values_keys_and_callback_count():
    serializer = UniversalSerializer()
    marker = object()
    calls = []

    def convert(value):
        calls.append(value)
        return {"v": NAN}

    data = {"values": [1.0, 2.0, NAN, marker, (3.0, INF)], NAN: 4}
    stream = io.StringIO()
    serializer.dump(data, stream, default=convert)
    assert stdlib_json.loads(stream.getvalue()) == {
        "values": [1.0, 2.0, None, {"v": None}, [3.0, None]],
        "null": 4,
    }
    assert calls == [marker]
    assert math.isnan(data["values"][2])
    stream = io.StringIO()
    with pytest.raises(JSONEncodeError, match="collision"):
        serializer.dump({"values": [{None: 1, "null": 2}]}, stream)
    assert stream.getvalue() == ""


@pytest.mark.parametrize("indent", [0, -1, 1, 4, "", "  ", "\t"])
def test_auto_indent_routes_to_stdlib_once(indent, monkeypatch):
    """Non-native indentation selects stdlib before visiting any input."""
    import orjson

    def fail(*args, **kwargs):
        raise AssertionError("orjson encoder was invoked")

    monkeypatch.setattr(orjson, "dumps", fail)
    marker = object()
    calls = []

    def convert(value):
        calls.append(value)
        return {"v": NAN, "text": "中文🌏"}

    obj = {"custom": marker}
    expected = stdlib_json.dumps(
        {"custom": {"v": None, "text": "中文🌏"}}, indent=indent, ensure_ascii=False
    )
    options = {"indent": indent, "ensure_ascii": False, "default": convert}
    assert dumps(obj, **options) == expected
    assert dumps(obj, ensure_str=False, **options) == expected.encode("utf-8")
    for stream in (io.StringIO(), io.BytesIO()):
        dump(obj, stream, **options)
        assert stream.getvalue() in (expected, expected.encode("utf-8"))
    assert calls == [marker] * 4
    with pytest.raises(JSONEncodeError, match="option"):
        dumps(obj, option=orjson.OPT_NAIVE_UTC, **options)
    with pytest.raises(JSONEncodeError, match="indent"):
        dumps(obj, backend="orjson", **options)
    assert calls == [marker] * 4


def test_indent_two_remains_native(monkeypatch):
    import orjson

    native_dumps = orjson.dumps
    calls = []

    def record(*args, **kwargs):
        calls.append(kwargs["option"])
        return native_dumps(*args, **kwargs)

    monkeypatch.setattr(orjson, "dumps", record)
    assert dumps({"a": 1}, indent=2) == '{\n  "a": 1\n}'
    assert len(calls) == 1 and calls[0] & orjson.OPT_INDENT_2


def test_auto_indent_preserves_non_finite_policy_and_separators():
    assert stdlib_json.loads(dumps({"v": INF}, indent=4)) == {"v": None}
    with pytest.raises(JSONEncodeError):
        dumps({"v": INF}, indent=4, non_finite="error")
    with pytest.raises(JSONEncodeError, match="collision"):
        dumps({NAN: 1, "null": 2}, indent=4)
    with pytest.raises(JSONEncodeError, match="separators"):
        dumps({"a": 1}, separators=(", ", ": "))
    assert dumps({"a": 1}, separators=(",", ":")) == '{"a":1}'
