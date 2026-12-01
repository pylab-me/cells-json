"""Non-finite float policy: one semantics on both backends.

Policy "null" (default) encodes inf/nan as null; policy "error" raises
JSONEncodeError naming the value path. The policy applies to values created
by type conversion (Decimal, to_dict(), ...) and to float dict keys, not
just to raw floats in the input tree.
"""

import io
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

BACKENDS = ["auto", "json"]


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


def test_allow_nan_removed():
    with pytest.raises(TypeError, match="non_finite"):
        dumps({"a": 1}, allow_nan=False)
    with pytest.raises(TypeError, match="non_finite"):
        JSONAdapter().dumps({"a": 1}, allow_nan=False)
    with pytest.raises(TypeError, match="non_finite"):
        UniversalSerializer().dumps({"a": 1}, allow_nan=False)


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
