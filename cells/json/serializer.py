"""Core JSON serializer module. / JSON 序列化器核心模块。

Provide general serialization logic for a range of Python data types. / 提供通用的 JSON 序列化逻辑，支持多种 Python 数据类型的序列化。
"""

import json
import math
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
    """Explicit policy wins; otherwise retain the selected backend's legacy behavior."""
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
            return lambda o: float(o)
        if isinstance(obj, UUID):
            return lambda o: str(o)
        if isinstance(obj, Enum):
            return lambda o: o.value
        if isinstance(obj, Path):
            return lambda o: o.as_posix()
        if isinstance(obj, (set, tuple)):
            return lambda o: list(o)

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

    def encode(self, obj: Any) -> Any:
        """Convert to JSON types, with recursive key and circular-marker semantics."""
        return _convert_tree(
            obj, self.default, self.non_finite,
            recursive=True, fail_on_circular=self._fail_on_circular,
        )

    def dumps(
        self, obj: Any, recursive: bool = False, *,
        non_finite: NonFinitePolicy | None = None,
        allow_nan: bool | None = None,
        **kwargs: Any,
    ) -> str:
        """Serialize with the stdlib encoder and a per-call numeric policy."""
        policy = resolve_non_finite(non_finite, allow_nan, self.non_finite)
        return _stdlib_dumps(
            obj, policy=policy, fallback=self.default,
            recursive=recursive or self._fail_on_circular or not kwargs.get("check_circular", True),
            fail_on_circular=self._fail_on_circular, **kwargs,
        )

    def dump(self, obj: Any, fp, **kwargs: Any) -> None:
        """Write the same serialized representation as dumps()."""
        fp.write(self.dumps(obj, **kwargs))


def _policy_path(path: str, key: Any) -> str:
    if isinstance(key, str) and key.isidentifier():
        return f"{path}.{key}"
    return f"{path}[{key!r}]"


def _non_finite_error(obj: Any, path: str, *, key: bool = False) -> JSONEncodeError:
    kind = "dict key" if key else "value"
    return JSONEncodeError(obj, f"non-finite float {kind} at {path}: {obj!r}")


def _convert_tree(
    obj: Any,
    default: Callable[[Any], Any],
    policy: _EncodingPolicy,
    *,
    recursive: bool = False,
    skipkeys: bool = False,
    fail_on_circular: bool = False,
    _seen: set[int] | None = None,
    _path: str = "$",
) -> Any:
    """One call-local walk; preserve unchanged native containers and callback priority."""
    if obj is None or isinstance(obj, (str, int, bool)):
        return obj
    if isinstance(obj, float):
        if math.isfinite(obj) or policy == "native":
            return obj
        if policy == "error":
            raise _non_finite_error(obj, _path)
        return None

    seen = set() if _seen is None else _seen
    obj_id = id(obj)
    if obj_id in seen:
        if fail_on_circular:
            raise CircularReferenceError(obj, _path)
        if recursive:
            return f"<CircularReference {type(obj).__name__}>"
        raise JSONEncodeError(obj, f"Circular reference detected at {_path}")
    seen.add(obj_id)

    def convert(value: Any, path: str) -> Any:
        return _convert_tree(
            value, default, policy, recursive=recursive, skipkeys=skipkeys,
            fail_on_circular=fail_on_circular, _seen=seen, _path=path,
        )

    try:
        if isinstance(obj, dict):
            # @AI: Check key collisions before inserting into the converted mapping.
            # A non-finite key is the JSON string "null", never the JSON value null.
            converted = {}
            normalized_null_key = False
            null_key_present = False
            changed = False
            for key, value in obj.items():
                if skipkeys and not isinstance(key, (str, int, float, bool, type(None))):
                    changed = True
                    continue
                path = _policy_path(_path, key) if policy == "error" else _path
                non_finite_key = isinstance(key, float) and not math.isfinite(key)
                new_key = str(key) if recursive else key
                if non_finite_key:
                    if policy == "error":
                        raise _non_finite_error(key, path, key=True)
                    if policy == "null":
                        new_key = "null" if recursive else None
                # Detect collisions in the JSON key namespace, not just Python equality.
                is_null_key = new_key is None or isinstance(new_key, str) and new_key == "null"
                if policy == "null" and is_null_key:
                    if null_key_present and (normalized_null_key or non_finite_key):
                        raise JSONEncodeError(key, f"non-finite dict key collision at {_path}")
                    null_key_present = True
                    normalized_null_key |= non_finite_key
                child = convert(value, path)
                converted[new_key] = child
                changed |= new_key is not key or child is not value
            return converted if changed else obj
        if isinstance(obj, (list, tuple)) or recursive and isinstance(obj, set):
            result = [
                convert(value, f"{_path}[{index}]" if policy == "error" else _path)
                for index, value in enumerate(obj)
            ]
            if not recursive and all(a is b for a, b in zip(obj, result)):
                return obj
            if recursive or isinstance(obj, (list, set)):
                return result
            return tuple(result)
        # Use the effective encoder's default, not a second independent type dispatcher.
        return convert(default(obj), _path)
    finally:
        seen.remove(obj_id)


def _stdlib_dumps(
    obj: Any,
    *,
    policy: _EncodingPolicy,
    fallback: Callable[[Any], Any],
    recursive: bool = False,
    fail_on_circular: bool = False,
    cls: Any = None,
    default: Any = None,
    **kwargs: Any,
) -> str:
    """Keep JSONEncoder construction and default callback precedence native."""
    try:
        encoder_type = json.JSONEncoder if cls is None else cls
        if default is None and encoder_type is json.JSONEncoder:
            default = fallback
        encoder = encoder_type(allow_nan=policy == "native", default=default, **kwargs)
        if policy != "native" or recursive:
            obj = _convert_tree(
                obj, encoder.default, policy, recursive=recursive,
                skipkeys=encoder.skipkeys, fail_on_circular=fail_on_circular,
            )
        return encoder.encode(obj)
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
    non_finite: str = "null",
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
