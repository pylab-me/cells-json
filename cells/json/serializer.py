"""Core JSON serializer module. / JSON 序列化器核心模块。

Provide general serialization logic for a range of Python data types. / 提供通用的 JSON 序列化逻辑，支持多种 Python 数据类型的序列化。
"""

from __future__ import annotations

import json
import math
import re
from collections.abc import Callable
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from enum import Enum
from pathlib import Path
from typing import Any, Literal
from uuid import UUID

from .exceptions import CircularReferenceError, JSONEncodeError, JSONSerializationError


try:
    import numpy as np

    HAS_NUMPY = True
except ImportError:
    HAS_NUMPY = False

try:
    import pandas as pd

    HAS_PANDAS = True
except ImportError:
    HAS_PANDAS = False

NonFinitePolicy = Literal["null", "error"]
_EncodingPolicy = Literal["null", "error", "native"]


def resolve_non_finite(
    non_finite: NonFinitePolicy | None,
    allow_nan: bool | None = None,
    fallback: NonFinitePolicy = "null",
) -> _EncodingPolicy:
    """Explicit policy wins; otherwise select stdlib-native behavior. / 显式策略优先，否则沿用所选后端的兼容行为。"""
    if non_finite is not None:
        if non_finite not in ("null", "error"):
            raise ValueError(f"non_finite must be 'null' or 'error', got {non_finite!r}")
        return non_finite
    if allow_nan is not None:
        return "native" if allow_nan else "error"
    return fallback


class UniversalSerializer:
    """General-purpose JSON serialization converter. / 通用 JSON 序列化转换器。

    Provide configurable serialization for the following types: / 提供灵活的类型序列化能力，支持以下类型：
    - **Dates and times**: `datetime`, `date`, `time` (ISO format), `timedelta` (total seconds). / **日期时间**: `datetime`, `date`, `time` (ISO 格式), `timedelta` (总秒数)。
    - **Numbers**: `Decimal` (converted to float). / **数值**: `Decimal` (转换为 float)。
    - **Identifiers**: `UUID` (converted to a string). / **标识符**: `UUID` (转换为字符串)。
    - **Enums**: `Enum` (converted to its value). / **枚举**: `Enum` (转换为其 value)。
    - **Paths**: `Path` (converted to a POSIX-style string). / **路径**: `Path` (转换为 POSIX 风格字符串)。
    - **Scientific computing**: / **科学计算**:
        - `numpy`: `ndarray` (converted to a list), `generic` (converted to a native type). / `numpy`: `ndarray` (转换为 list), `generic` 类型 (转换为对应原生类型)。
        - `pandas`: `DataFrame` (converted to records), `Series` (converted to a dict/list). / `pandas`: `DataFrame` (转换为记录列表), `Series` (转换为 dict/list)。
    - **Containers**: `set`, `tuple` (converted to a list). / **容器**: `set`, `tuple` (转换为 list)。
    - **Custom objects**: / **自定义对象**:
        - Prefer the `to_dict()` method. / 优先调用 `to_dict()` 方法。
        - Then try the `__dict__` or `__slots__` attributes. / 其次尝试使用 `__dict__` 或 `__slots__` 属性。

    Examples:
        ```python
        import json
        from datetime import datetime

        serializer = UniversalSerializer()
        data = {"now": datetime.now()}
        json.dumps(data, default=serializer.default)
        ```
    """

    def __init__(
        self,
        default: Callable[[Any], Any] | None = None,
        strict: bool = False,
        ignore_unknown: bool = False,
        fail_on_circular: bool = False,
        use_dict: bool | None = None,
        non_finite: NonFinitePolicy = "null",
    ):
        """Initialize the serializer. / 初始化序列化器。

        Args:
            default: Custom fallback serialization function. / 自定义的兜底序列化函数。
            strict: Strict mode; raise an exception for unknown types when True. / 严格模式。如果为 True，遇到未知类型将抛出异常。
            ignore_unknown: Whether to ignore unknown types by serializing them as None. / 是否忽略未知类型（序列化为 None）。
            fail_on_circular: Whether to raise on circular references; return a marker string when False. / 发现循环引用时是否抛出异常。如果为 False，则返回标记字符串。
            use_dict: Whether to inspect __dict__ or __slots__; the default depends on ignore_unknown. / 是否尝试通过 __dict__ 或 __slots__ 序列化自定义对象。默认根据 ignore_unknown 自动决定。
            non_finite: Policy for non-finite floats (inf/nan, including values produced by type conversion and float dict keys): "null" encodes them as null, "error" raises JSONEncodeError with the value path. / 非有限浮点（inf/nan，含类型转换产生的值与 float 字典键）的策略："null" 编码为 null，"error" 抛 JSONEncodeError 并带值路径。
        """
        if non_finite not in ("null", "error"):
            raise ValueError(f"non_finite must be 'null' or 'error', got {non_finite!r}")
        self._custom_default = default
        self._strict = strict
        self._ignore_unknown = ignore_unknown
        self._fail_on_circular = fail_on_circular
        self._use_dict = use_dict if use_dict is not None else not ignore_unknown
        self.non_finite = non_finite
        self._type_cache: dict[type, Callable[[Any], Any]] = {}

    def _handle_unknown(self, obj: Any) -> Any:
        """Apply shared handling for unknown types. / 处理未知类型的统一逻辑。

        Args:
            obj: An object of an unknown type. / 未知类型的对象。

        Returns:
            Any: The converted result, such as None. / 转换后的结果（如 None）。

        Raises:
            JSONEncodeError: Raised when conversion fails and ignoring unknown types is disabled. / 当无法处理且未开启忽略模式时抛出。
        """
        if self._custom_default:
            return self._custom_default(obj)
        if self._ignore_unknown:
            return None
        raise JSONEncodeError(obj)

    def default(self, obj: Any) -> Any:
        """Provide a single-level callback for the JSON engine (fast path). / 提供给 JSON 引擎的单层回调 (Fast Path)。

        Args:
            obj: The object to convert. / 待转换的对象。

        Returns:
            Any: The converted object in a basic Python type. / 转换后的基础 Python 类型对象。

        Raises:
            JSONEncodeError: Raised when conversion fails. / 转换失败时抛出。
        """
        obj_type = type(obj)
        if handler := self._type_cache.get(obj_type):
            return handler(obj)

        handler = self._get_handler(obj)
        if handler:
            self._type_cache[obj_type] = handler
            return handler(obj)

        return self._handle_unknown(obj)

    def _get_handler(self, obj: Any) -> Callable[[Any], Any] | None:
        """Find and return a conversion handler for the object. / 查找并返回对象的转换函数。"""
        # 1. Basic types / 基础类型
        if isinstance(obj, (datetime, date, time)):
            return lambda o: o.isoformat()
        if isinstance(obj, timedelta):
            return lambda o: o.total_seconds()
        if isinstance(obj, Decimal):
            return float
        if isinstance(obj, UUID):
            return str
        if isinstance(obj, Enum):
            return lambda o: o.value
        if isinstance(obj, Path):
            return lambda o: o.as_posix()
        if isinstance(obj, (set, tuple)):
            return list

        # 2. Scientific computing / 科学计算
        if HAS_NUMPY:
            if isinstance(obj, np.ndarray):
                return lambda o: o.tolist()
            if isinstance(obj, np.generic):
                return lambda o: o.item()
        if HAS_PANDAS:
            if isinstance(obj, pd.DataFrame):
                return lambda o: o.to_dict("records")
            if isinstance(obj, pd.Series):
                if obj.name is not None:
                    return lambda o: {str(o.name): o.tolist()}
                return lambda o: o.to_dict()

        # 3. Custom objects / 自定义对象
        if not self._strict:
            if hasattr(obj, "to_dict") and callable(obj.to_dict):
                return lambda o: o.to_dict()
            if self._use_dict:
                if hasattr(obj, "__dict__"):
                    return lambda o: o.__dict__
                if hasattr(obj, "__slots__"):
                    return lambda o: {s: getattr(o, s) for s in o.__slots__ if hasattr(o, s)}

        return None

    # Public conversion and encoding APIs / 公共转换与编码接口

    def encode(self, obj: Any) -> Any:
        """Convert an object tree to basic Python types. / 转换对象树为基础 Python 类型。

        Keys are stringified and circular markers are retained unless
        fail_on_circular is enabled. Non-finite values remain Python floats;
        encoding policy is applied only by dump/dumps.
        字典键字符串化；循环引用遵循 fail_on_circular；非有限值仍保留为
        Python float，由 dump/dumps 应用输出策略。
        """
        return _serialize_recursive(obj, self.default, set(), self._fail_on_circular)

    def dumps(
        self,
        obj: Any,
        recursive: bool = False,
        *,
        non_finite: NonFinitePolicy | None = None,
        allow_nan: bool | None = None,
        **kwargs: Any,
    ) -> str:
        """Serialize to a JSON string. / 序列化为 JSON 字符串。

        Args:
            obj: Input object. / 待转换对象。
            recursive: Enable recursive key conversion and circular markers. / 递归转换键并处理循环引用。
            non_finite: Override the instance policy. / 覆盖实例的非有限值策略。
            allow_nan: Legacy compatibility; explicit non_finite takes precedence. / 兼容参数，显式 non_finite 优先。
            **kwargs: Standard-library encoder options. / 标准库编码参数。

        Returns:
            str: Encoded JSON text. / JSON 字符串。
        """
        policy = resolve_non_finite(non_finite, allow_nan, self.non_finite)
        return _stdlib_dumps(
            obj,
            policy=policy,
            fallback=self.default,
            recursive=recursive or self._fail_on_circular or not kwargs.get("check_circular", True),
            fail_on_circular=self._fail_on_circular,
            **kwargs,
        )

    def dump(
        self,
        obj: Any,
        fp: Any,
        *,
        non_finite: NonFinitePolicy | None = None,
        allow_nan: bool | None = None,
        **kwargs: Any,
    ) -> None:
        """Write JSON in encoder-generated chunks. / 按编码器生成的分块写入 JSON。

        Uses the same conversion policy as dumps(), without joining the
        entire output into a string. / 与 dumps 共用转换策略，不拼接完整输出。
        """
        policy = resolve_non_finite(non_finite, allow_nan, self.non_finite)
        try:
            encoder, converted = _prepare_stdlib_encoding(
                obj,
                policy=policy,
                fallback=self.default,
                recursive=self._fail_on_circular or not kwargs.get("check_circular", True),
                fail_on_circular=self._fail_on_circular,
                **kwargs,
            )
            for chunk in encoder.iterencode(converted):
                fp.write(chunk)
        except JSONEncodeError:
            raise
        except (TypeError, ValueError, RecursionError) as exc:
            raise JSONEncodeError(obj, str(exc)) from exc


# Numeric and key policy / 数值与键策略


def _policy_path(path: str, key: Any) -> str:
    """Append a mapping key to an error path. / 构造字典键错误路径。"""
    if isinstance(key, str) and key.isidentifier():
        return f"{path}.{key}"
    return f"{path}[{key!r}]"


def _non_finite_error(obj: Any, path: str, *, key: bool = False) -> JSONEncodeError:
    """Create a path-aware numeric policy error. / 构造包含位置路径的数值策略异常。"""
    kind = "dict key" if key else "value"
    return JSONEncodeError(obj, f"non-finite float {kind} at {path}: {obj!r}")


# Independent normalization path / 独立 null 归一化路径


def _normalize_null(
    obj: Any,
    default: Callable[[Any], Any] | None,
    seen: set[int],
    skipkeys: bool,
) -> Any:
    """Normalize values and numeric keys without strict-mode or recursive-mode branches.
    归一化数值及数值键，不执行严格模式或显式递归模式的分支。
    """
    kind = type(obj)
    if kind is float:
        return obj if math.isfinite(obj) else None
    if obj is None or kind in (str, int, bool):
        return obj
    if isinstance(obj, (str, int, bool)):
        return obj
    if isinstance(obj, float):
        return obj if math.isfinite(obj) else None

    if default is None and not isinstance(obj, (dict, list, tuple)):
        return obj
    identity = id(obj)
    if identity in seen:
        raise JSONEncodeError(obj, "Circular reference detected at $")
    seen.add(identity)
    try:
        if isinstance(obj, dict):
            result = {}
            null_key_present = False
            changed = False
            for key, value in obj.items():
                if type(key) is str:
                    new_key = key
                else:
                    if skipkeys and not isinstance(key, (str, int, float, bool, type(None))):
                        changed = True
                        continue
                    new_key = None if isinstance(key, float) and not math.isfinite(key) else key
                # Distinct Python keys may encode to the same JSON null key.
                # 不同 Python 键可能编码为同一个 JSON null 键。
                if new_key is None or isinstance(new_key, str) and new_key == "null":
                    if null_key_present:
                        raise JSONEncodeError(key, "non-finite/null dict key collision at $")
                    null_key_present = True
                # Native scalars stay inside the current loop. / 原生标量在当前循环内处理。
                value_type = type(value)
                if value_type is float:
                    child = value if math.isfinite(value) else None
                elif value is None or value_type in (str, int, bool):
                    child = value
                else:
                    child = _normalize_null(value, default, seen, skipkeys)
                result[new_key] = child
                changed |= child is not value or new_key is not key
            return result if changed else obj

        if isinstance(obj, (list, tuple)):
            # Keep unchanged sequences, particularly before streaming.
            # 未发生归一化的序列直接复用，避免流式写入前物化整个容器。
            result = None
            for index, item in enumerate(obj):
                kind = type(item)
                if kind is float:
                    child = item if math.isfinite(item) else None
                elif item is None or kind in (str, int, bool):
                    child = item
                else:
                    child = _normalize_null(item, default, seen, skipkeys)
                if result is None:
                    if child is item:
                        continue
                    result = list(obj[:index])
                result.append(child)
            if result is None:
                return obj
            return result if isinstance(obj, list) else tuple(result)

        return _normalize_null(default(obj), default, seen, skipkeys)
    finally:
        seen.remove(identity)


# Independent strict path / 独立 error 校验路径


def _convert_strict(
    obj: Any,
    default: Callable[[Any], Any],
    seen: set[int],
    skipkeys: bool,
    path: str = "$",
) -> Any:
    """Reject non-finite values and keys with their paths. / 拒绝非有限值及键，并报告路径。"""
    kind = type(obj)
    if kind is float:
        if not math.isfinite(obj):
            raise _non_finite_error(obj, path)
        return obj
    if obj is None or kind in (str, int, bool):
        return obj
    if isinstance(obj, (str, int, bool)):
        return obj
    if isinstance(obj, float):
        if not math.isfinite(obj):
            raise _non_finite_error(obj, path)
        return obj

    identity = id(obj)
    if identity in seen:
        raise JSONEncodeError(obj, f"Circular reference detected at {path}")
    seen.add(identity)
    try:
        if isinstance(obj, dict):
            result = {}
            changed = False
            null_key_present = False
            for key, value in obj.items():
                if type(key) is not str:
                    if skipkeys and not isinstance(key, (str, int, float, bool, type(None))):
                        changed = True
                        continue
                    if isinstance(key, float) and not math.isfinite(key):
                        raise _non_finite_error(key, _policy_path(path, key), key=True)
                if key is None or isinstance(key, str) and key == "null":
                    if null_key_present:
                        raise JSONEncodeError(key, f"non-finite/null dict key collision at {path}")
                    null_key_present = True
                # Format paths only when descending or reporting errors.
                # 仅在深入子对象或报错时构造路径。
                value_type = type(value)
                if value_type is float:
                    if not math.isfinite(value):
                        raise _non_finite_error(value, _policy_path(path, key))
                    child = value
                elif value is None or value_type in (str, int, bool):
                    child = value
                else:
                    child = _convert_strict(value, default, seen, skipkeys, _policy_path(path, key))
                result[key] = child
                changed |= child is not value
            return result if changed else obj

        if isinstance(obj, (list, tuple)):
            # Finite native scalars do not need path strings or recursive calls.
            # 有限原生标量不需要路径字符串或递归调用。
            result = None
            for index, item in enumerate(obj):
                item_type = type(item)
                if item_type is float:
                    if not math.isfinite(item):
                        raise _non_finite_error(item, f"{path}[{index}]")
                    child = item
                elif item is None or item_type in (str, int, bool):
                    child = item
                else:
                    child = _convert_strict(item, default, seen, skipkeys, f"{path}[{index}]")
                if result is None:
                    if child is item:
                        continue
                    result = list(obj[:index])
                result.append(child)
            if result is None:
                return obj
            return result if isinstance(obj, list) else tuple(result)

        return _convert_strict(default(obj), default, seen, skipkeys, path)
    finally:
        seen.remove(identity)


# Pure object conversion / 纯对象转换
def _serialize_recursive(
    obj: Any,
    default: Callable[[Any], Any],
    seen: set[int],
    fail_on_circular: bool,
) -> Any:
    """Explicit conversion without encoding policy. / 不带编码策略的显式对象转换。"""
    if obj is None or isinstance(obj, (str, int, float, bool)):
        return obj
    identity = id(obj)
    if identity in seen:
        if fail_on_circular:
            raise CircularReferenceError(obj)
        return f"<CircularReference {type(obj).__name__}>"
    seen.add(identity)
    try:
        if isinstance(obj, dict):
            return {
                str(key): _serialize_recursive(value, default, seen, fail_on_circular)
                for key, value in obj.items()
            }
        if isinstance(obj, (list, tuple, set)):
            return [_serialize_recursive(value, default, seen, fail_on_circular) for value in obj]
        return _serialize_recursive(default(obj), default, seen, fail_on_circular)
    finally:
        seen.remove(identity)


# Explicit recursive conversion / 显式递归转换


def _convert_recursive(
    obj: Any,
    default: Callable[[Any], Any],
    policy: _EncodingPolicy,
    seen: set[int],
    skipkeys: bool,
    fail_on_circular: bool,
    path: str = "$",
) -> Any:
    """Convert keys and containers for the safe API; retain its cycle semantics.
    为安全接口转换键及容器，保留循环引用语义。
    """
    if obj is None or isinstance(obj, (str, int, bool)):
        return obj
    if isinstance(obj, float):
        if policy == "native" or math.isfinite(obj):
            return obj
        if policy == "error":
            raise _non_finite_error(obj, path)
        return None

    identity = id(obj)
    if identity in seen:
        if fail_on_circular:
            raise CircularReferenceError(obj, path)
        return f"<CircularReference {type(obj).__name__}>"

    seen.add(identity)
    try:
        if isinstance(obj, dict):
            result = {}
            null_key_present = False
            for key, value in obj.items():
                if skipkeys and not isinstance(key, (str, int, float, bool, type(None))):
                    continue
                child_path = _policy_path(path, key) if policy == "error" else path
                if isinstance(key, float) and not math.isfinite(key):
                    if policy == "error":
                        raise _non_finite_error(key, child_path, key=True)
                    new_key = "null" if policy == "null" else json.dumps(key)
                else:
                    new_key = key if type(key) is str else str(key)
                if key is None or new_key == "null":
                    if null_key_present:
                        raise JSONEncodeError(key, f"non-finite/null dict key collision at {path}")
                    null_key_present = True
                result[new_key] = _convert_recursive(
                    value, default, policy, seen, skipkeys, fail_on_circular, child_path
                )
            return result

        if isinstance(obj, (list, tuple, set)):
            return [
                _convert_recursive(
                    item,
                    default,
                    policy,
                    seen,
                    skipkeys,
                    fail_on_circular,
                    f"{path}[{index}]" if policy == "error" else path,
                )
                for index, item in enumerate(obj)
            ]

        return _convert_recursive(
            default(obj), default, policy, seen, skipkeys, fail_on_circular, path
        )
    finally:
        seen.remove(identity)


# Native null encoding / 原生编码与按需归一化
# The common path does not traverse the Python object graph.
# 常规路径不预遍历 Python 对象树。
_SPECIAL_TOKENS = re.compile(r'"(?:[^"\\]|\\.)*"|NaN|-?Infinity')
_SPECIAL_KEY = re.compile(r'"(?:NaN|-?Infinity)"[ \t\r\n]*:')
_KEY_NAMES = ("NaN", "Infinity", "-Infinity")


class _ObjectPairs(list):
    """Retain key order and duplicates on the exceptional path. / 异常路径保留键顺序及重复键。"""


def _check_text_null_keys(text: str) -> None:
    end = text.rfind('"') + 1
    first = text.find('"null"', 0, end)
    if first < 0 or text.find('"null"', first + 6, end) < 0:
        return

    def check(pairs):
        if sum(key == "null" for key, _ in pairs) > 1:
            raise JSONEncodeError(message='non-finite/null dict key collision: "null"')
        return dict(pairs)

    json.loads(text, object_pairs_hook=check)


def _special_key_origins(source: Any, output: Any, skipkeys: bool, flags: list[bool]) -> None:
    """Resolve ambiguous key tokens against the original graph only on demand.
    仅在实际出现歧义键时，依据原始对象确定键的来源。
    Callback-produced containers were already normalized by the callback.
    """
    if isinstance(output, _ObjectPairs):
        if isinstance(source, dict):
            items = (
                [
                    (k, v)
                    for k, v in source.items()
                    if isinstance(k, (str, int, float, bool, type(None)))
                ]
                if skipkeys
                else list(source.items())
            )
            if len(items) != len(output):
                raise JSONEncodeError(message="input mapping changed during JSON encoding")
            for (raw_key, raw_value), (encoded_key, child) in zip(items, output, strict=False):
                if isinstance(raw_key, str):
                    expected = raw_key
                elif raw_key is None:
                    expected = "null"
                elif raw_key is True:
                    expected = "true"
                elif raw_key is False:
                    expected = "false"
                elif isinstance(raw_key, float):
                    expected = json.dumps(raw_key)
                else:
                    expected = int.__repr__(raw_key)
                if expected != encoded_key:
                    raise JSONEncodeError(message="input mapping changed during JSON encoding")
                if encoded_key in _KEY_NAMES:
                    flags.append(isinstance(raw_key, float))
                _special_key_origins(raw_value, child, skipkeys, flags)
        else:
            for key, child in output:
                if key in _KEY_NAMES:
                    flags.append(False)
                _special_key_origins(None, child, skipkeys, flags)
    elif isinstance(output, list):
        if isinstance(source, (list, tuple)):
            if len(source) != len(output):
                raise JSONEncodeError(message="input sequence changed during JSON encoding")
            for raw_value, child in zip(source, output, strict=False):
                _special_key_origins(raw_value, child, skipkeys, flags)
        else:
            for child in output:
                _special_key_origins(None, child, skipkeys, flags)


def _normalize_encoded_null(text: str, source: Any, skipkeys: bool) -> str:
    """Only inspect numeric tokens if native output contains a special spelling.
    仅当原生输出含特殊数值拼写时检查 token，保留所有字符串内容。
    """
    if "NaN" not in text and "Infinity" not in text:
        _check_text_null_keys(text)
        return text

    flags = []
    if _SPECIAL_KEY.search(text):
        _special_key_origins(
            source, json.loads(text, object_pairs_hook=_ObjectPairs), skipkeys, flags
        )
    origins = iter(flags)

    def replace(match):
        token = match.group()
        if token[0] != '"':
            return "null"
        if token[1:-1] in _KEY_NAMES and _SPECIAL_KEY.match(text, match.start()):
            try:
                numeric_key = next(origins)
            except StopIteration:
                raise JSONEncodeError(message="could not resolve special JSON key origin") from None
            if numeric_key:
                return '"null"'
        return token

    result = _SPECIAL_TOKENS.sub(replace, text)
    if next(origins, None) is not None:
        raise JSONEncodeError(message="could not resolve special JSON key origin")
    _check_text_null_keys(result)
    return result


def _native_null_dumps(obj: Any, encoder: json.JSONEncoder) -> str:
    # A scalar-returning builtin cannot introduce dictionary keys.
    # 保证只返回标量的内置回调不会产生字典键。
    default = encoder.default
    if default is not float and default is not str and default is not int and default is not bool:
        skipkeys = encoder.skipkeys

        def callback(value):
            converted = default(value)
            # Leave scalar values to the native encoder and output token check.
            # 回调产出的标量交由原生编码及 token 检查。
            if type(converted) is float:
                return converted
            if isinstance(converted, (dict, list, tuple)):
                return _normalize_null(converted, None, set(), skipkeys)
            return converted

        encoder.default = callback
    encoder.allow_nan = True
    return _normalize_encoded_null(encoder.encode(obj), obj, encoder.skipkeys)


def _native_strict_dumps(obj: Any, encoder: json.JSONEncoder) -> str:
    """Native float validation; replay only recorded callback results on failure.
    原生浮点校验；仅在失败时复用已记录的回调结果定位，不重复调用用户回调。
    """
    default = encoder.default
    converted = []

    def callback(value):
        result = default(value)
        converted.append((value, result))
        return result

    encoder.default = callback
    encoder.allow_nan = False
    try:
        return encoder.encode(obj)
    except ValueError as exc:
        if not str(exc).startswith("Out of range float values are not JSON compliant"):
            raise
        results = iter(converted)

        def replay(value):
            original, result = next(results, (None, None))
            if original is not value:
                raise LookupError("callback traversal changed")
            return result

        # The native error is authoritative. Never retry the user callback.
        # 原生异常为准；不重新执行用户回调。
        try:
            _convert_strict(obj, replay, set(), encoder.skipkeys)
        except JSONEncodeError:
            raise
        except (LookupError, TypeError, ValueError, RecursionError):
            pass
        raise


# Standard-library encoding boundary / 标准库编码边界


def _prepare_stdlib_encoding(
    obj: Any,
    *,
    policy: _EncodingPolicy,
    fallback: Callable[[Any], Any],
    recursive: bool = False,
    fail_on_circular: bool = False,
    cls: Any = None,
    default: Any = None,
    **kwargs: Any,
) -> tuple[json.JSONEncoder, Any]:
    """Resolve the encoder and prepare input once for dump/dumps. / 选择实际编码器，为 dump/dumps 共用一次输入转换。"""
    encoder_type = json.JSONEncoder if cls is None else cls
    if default is None and encoder_type is json.JSONEncoder:
        default = fallback
    encoder = encoder_type(allow_nan=policy == "native", default=default, **kwargs)
    # Select the execution path once, before entering the object tree.
    # 进入对象树之前一次性选择执行路径。
    if recursive:
        obj = _convert_recursive(
            obj, encoder.default, policy, set(), encoder.skipkeys, fail_on_circular
        )
    elif policy == "null":
        obj = _normalize_null(obj, encoder.default, set(), encoder.skipkeys)
    elif policy == "error":
        obj = _convert_strict(obj, encoder.default, set(), encoder.skipkeys)
    return encoder, obj


def _stdlib_dumps(obj: Any, **kwargs: Any) -> str:
    """Select the native or explicit policy path once. / 一次性选择原生或显式策略路径。"""
    try:
        separators = kwargs.get("separators")
        indent = kwargs.get("indent")
        policy = kwargs["policy"]
        if (
            policy in ("null", "error")
            and not kwargs.get("recursive")
            and not kwargs.get("fail_on_circular")
            and kwargs.get("check_circular", True)
            and kwargs.get("cls") in (None, json.JSONEncoder)
            and not kwargs.get("sort_keys")
            and (separators is None or separators in ((",", ":"), (", ", ": "), (",", ": ")))
            and (not isinstance(indent, str) or not indent.strip())
        ):
            encoder, _ = _prepare_stdlib_encoding(obj, **{**kwargs, "policy": "native"})
            if policy == "null":
                return _native_null_dumps(obj, encoder)
            result = _native_strict_dumps(obj, encoder)
            _check_text_null_keys(result)
            return result
        encoder, converted = _prepare_stdlib_encoding(obj, **kwargs)
        result = encoder.encode(converted)
        if (separators is None or separators in ((",", ":"), (", ", ": "), (",", ": "))) and (
            not isinstance(indent, str) or not indent.strip()
        ):
            _check_text_null_keys(result)
        return result
    except JSONEncodeError:
        raise
    except (TypeError, ValueError, RecursionError) as exc:
        raise JSONEncodeError(obj, str(exc)) from exc


def universal_serializer(obj: Any) -> Any:
    """Convenience serialization callback. / 快捷回调函数。

    Args:
        obj: The object to convert. / 待转换的对象。

    Returns:
        Any: The conversion result. / 转换结果。
    """
    return UniversalSerializer().default(obj)


def safe_json_dumps(
    data: Any,
    *,
    ignore_errors: bool = False,
    default_value: str = "null",
    strict: bool = False,
    ignore_unknown: bool = False,
    fail_on_circular: bool = False,
    use_dict: bool | None = None,
    non_finite: NonFinitePolicy | None = None,
    allow_nan: bool | None = None,
    **kwargs: Any,
) -> str:
    """Serialize JSON safely with explicit configuration parameters. / 安全的 JSON 序列化函数 (显式参数版)。

    Args:
        data: The data to serialize. / 待序列化的数据。
        ignore_errors: Whether to return default_value for handled serialization errors. / 发生错误时是否忽略并返回 default_value。
        default_value: Fallback string returned when errors are ignored. / 忽略错误时返回的默认字符串。
        strict: Strict mode; raise an exception for unknown types. / 严格模式，遇到未知类型抛出异常。
        ignore_unknown: Ignore unknown types by serializing them as None. / 忽略未知类型，序列化为 None。
        fail_on_circular: Raise on circular references (return a marker string when False). / 发现循环引用时抛出异常 (False 则返回 marker 字符串)。
        use_dict: Whether to automatically serialize custom objects using __dict__. / 是否自动使用 __dict__ 序列化自定义对象。
        non_finite: Override the encoding policy. / 覆盖非有限值编码策略。
        allow_nan: Legacy compatibility; explicit non_finite takes precedence. / 兼容参数，显式 non_finite 优先。
        **kwargs: Arguments passed to json.dumps, such as indent and ensure_ascii. / 传递给 json.dumps 的参数 (如 indent, ensure_ascii 等)。

    Returns:
        str: JSON string. / JSON 字符串。

    Raises:
        JSONEncodeError: Raised when serialization fails and ignore_errors is disabled. / 序列化失败且未开启 ignore_errors 时抛出。
        CircularReferenceError: Raised when a cycle is detected and fail_on_circular is enabled. / 发现循环引用且开启了 fail_on_circular时抛出。

    Examples:
        ```python
        from datetime import datetime

        data = {"time": datetime.now()}
        safe_json_dumps(data, indent=2)
        ```
    """
    try:
        serializer = UniversalSerializer(
            strict=strict,
            ignore_unknown=ignore_unknown,
            fail_on_circular=fail_on_circular,
            use_dict=use_dict,
        )
        return serializer.dumps(
            data, recursive=True, non_finite=non_finite, allow_nan=allow_nan, **kwargs
        )
    except (JSONSerializationError, JSONEncodeError, CircularReferenceError):
        if ignore_errors:
            return default_value
        raise
