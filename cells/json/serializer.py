"""Core JSON serializer module. / JSON 序列化器核心模块。

Provide general serialization logic for a range of Python data types. / 提供通用的 JSON 序列化逻辑，支持多种 Python 数据类型的序列化。
"""

from __future__ import annotations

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
    """Explicit policy wins; otherwise retain the selected backend's legacy behavior. / 显式策略优先，否则沿用所选后端的兼容行为。"""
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

    # Public conversion and encoding APIs / 公共转换与编码接口

    def encode(self, obj: Any) -> Any:
        """Convert an object tree to basic Python types. / 转换对象树为基础 Python 类型。

        Keys are stringified and circular markers are retained unless
        fail_on_circular is enabled. Non-finite values remain Python floats;
        encoding policy is applied only by dump/dumps.
        字典键字符串化；循环引用遵循 fail_on_circular；非有限值仍保留为
        Python float，由 dump/dumps 应用输出策略。
        """
        return _convert_tree(
            obj,
            self.default,
            "native",
            recursive=True,
            fail_on_circular=self._fail_on_circular,
        )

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


def _convert_float(value: float, policy: _EncodingPolicy, path: str) -> float | None:
    """Apply encoding policy to a float value, not its enclosing object. / 仅对浮点值应用编码策略，不改变其所属对象的类型转换规则。"""
    if policy == "native" or math.isfinite(value):
        return value
    if policy == "error":
        raise _non_finite_error(value, path)
    return None


def _convert_key(key: Any, policy: _EncodingPolicy, path: str, recursive: bool) -> Any:
    """Check the original key before stringification. / 字符串化前检查原始键。"""
    if isinstance(key, float) and not math.isfinite(key):
        if policy == "error":
            raise _non_finite_error(key, path, key=True)
        if policy == "null":
            return "null" if recursive else None
    return str(key) if recursive else key


# Container conversion / 容器转换

def _convert_mapping(
    obj: dict,
    convert: Callable[[Any, str], Any],
    policy: _EncodingPolicy,
    path: str,
    *,
    recursive: bool,
    skipkeys: bool,
) -> dict:
    """Filter keys, resolve key policy, then convert retained values. / 先过滤键，再处理键策略，最后转换保留成员的值。"""
    result = {}
    null_key_present = False
    changed = False
    error_mode = policy == "error"
    null_mode = policy == "null"
    for key, value in obj.items():
        # @AI: Ordinary string keys need neither conversion nor type filtering.
        # 普通字符串键无需转换或类型过滤。
        if type(key) is str:
            new_key = key
            child_path = _policy_path(path, key) if error_mode else path
        else:
            # A skipped key must never trigger value conversion or validation.
            # 被跳过的键不得触发对应值的转换或校验。
            if skipkeys and not isinstance(key, (str, int, float, bool, type(None))):
                changed = True
                continue
            child_path = _policy_path(path, key) if error_mode else path
            new_key = _convert_key(key, policy, child_path, recursive)

        # JSON keys are strings; None and "null" share the same encoded key.
        # JSON 对象键为字符串；None 与 "null" 的编码键相同。
        if null_mode and (new_key is None or isinstance(new_key, str) and new_key == "null"):
            if null_key_present:
                raise JSONEncodeError(key, f"non-finite/null dict key collision at {path}")
            null_key_present = True

        child = convert(value, child_path)
        result[new_key] = child
        changed |= new_key is not key or child is not value
    return result if changed else obj


def _convert_sequence(
    obj: list | tuple | set,
    convert: Callable[[Any, str], Any],
    policy: _EncodingPolicy,
    path: str,
    *,
    recursive: bool,
) -> list | tuple:
    """Convert sequences with copy-on-first-change. / 序列仅在首次发生变化时复制。"""
    error_mode = policy == "error"
    native_mode = policy == "native"
    result = [] if recursive else None
    for index, item in enumerate(obj):
        # @AI: Exact primitive types can bypass recursive dispatch.
        # 精确匹配的原生标量可跳过递归分派。
        kind = type(item)
        if kind is float:
            if native_mode or math.isfinite(item):
                child = item
            elif error_mode:
                raise _non_finite_error(item, f"{path}[{index}]")
            else:
                child = None
        elif item is None or kind in (str, int, bool):
            child = item
        else:
            child = convert(item, f"{path}[{index}]" if error_mode else path)

        if result is None:
            if child is item:
                continue
            result = list(obj[:index])
        result.append(child)

    if result is None:
        return obj
    if recursive or isinstance(obj, list):
        return result
    return tuple(result)



# Traversal and dispatch / 遍历与分派

def _convert_tree(
    obj: Any,
    default: Callable[[Any], Any],
    policy: _EncodingPolicy,
    *,
    recursive: bool = False,
    skipkeys: bool = False,
    fail_on_circular: bool = False,
) -> Any:
    """Walk one tree with call-local cycle state and the effective default callback. / 使用调用级循环状态和有效 default 回调遍历对象树。"""
    seen: set[int] = set()

    def visit(value: Any, path: str) -> Any:
        # 1. Scalar values / 标量值
        if value is None or isinstance(value, (str, int, bool)):
            return value
        if isinstance(value, float):
            return _convert_float(value, policy, path)

        # 2. Active ancestry / 当前递归路径，包含自定义对象
        identity = id(value)
        if identity in seen:
            if fail_on_circular:
                raise CircularReferenceError(value, path)
            if recursive:
                return f"<CircularReference {type(value).__name__}>"
            raise JSONEncodeError(value, f"Circular reference detected at {path}")

        seen.add(identity)
        try:
            # 3. Container dispatch / 容器分派
            if isinstance(value, dict):
                return _convert_mapping(
                    value, visit, policy, path, recursive=recursive, skipkeys=skipkeys
                )
            if isinstance(value, (list, tuple)) or recursive and isinstance(value, set):
                return _convert_sequence(value, visit, policy, path, recursive=recursive)

            # 4. Unsupported types: delegate to the effective default callback.
            # 不支持的类型交由有效 default 回调转换，并继续检查转换结果。
            return visit(default(value), path)
        finally:
            seen.remove(identity)

    return visit(obj, "$")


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
    if policy != "native" or recursive:
        obj = _convert_tree(
            obj,
            encoder.default,
            policy,
            recursive=recursive,
            skipkeys=encoder.skipkeys,
            fail_on_circular=fail_on_circular,
        )
    return encoder, obj


# Experiment: native Python encoder, one traversal / 实验：标准库 Python 编码器单遍转换

def _single_pass_null_dumps(obj: Any, encoder: json.JSONEncoder) -> str:
    """Encode native values and default results in one pass. / 单遍编码原生值和回调结果。

    Uses CPython's private Python encoder hook for this benchmark only.
    仅在性能实验中使用 CPython 私有 Python 编码器接口。
    """
    def floatstr(value: float) -> str:
        return float.__repr__(value) if math.isfinite(value) else "null"

    quote = (
        json.encoder.encode_basestring_ascii if encoder.ensure_ascii
        else json.encoder.encode_basestring
    )
    indent = encoder.indent
    if indent is not None and not isinstance(indent, str):
        indent = " " * indent

    # The native Python iterator handles keys, callbacks and circular references.
    # 由标准库 Python 迭代器处理键、回调和循环引用。
    iterate = json.encoder._make_iterencode(
        {}, encoder.default, quote, indent, floatstr,
        encoder.key_separator, encoder.item_separator,
        encoder.sort_keys, encoder.skipkeys, False,
    )
    result = "".join(iterate(obj, 0))

    # Check normalized null key collisions without confusing string values with keys.
    # 检查归一化 null 键冲突，不将字符串值误判为对象键。
    if result.count('"null"') >= 2:
        def check_pairs(pairs):
            if sum(key == "null" for key, _ in pairs) > 1:
                raise JSONEncodeError(message='non-finite/null dict key collision: "null"')
            return dict(pairs)

        json.loads(result, object_pairs_hook=check_pairs)
    return result


def _can_use_single_pass(kwargs: dict) -> bool:
    """Keep existing contracts for special encoders/options. / 特殊编码器和选项保留原有契约。"""
    separators = kwargs.get("separators")
    return (
        kwargs["policy"] == "null"
        and not kwargs.get("recursive")
        and not kwargs.get("fail_on_circular")
        and kwargs.get("cls") in (None, json.JSONEncoder)
        and not kwargs.get("sort_keys")
        and kwargs.get("check_circular", True)
        and (
            separators is None
            or (separators[0].strip() == "," and separators[1].strip() == ":")
        )
        and (not isinstance(kwargs.get("indent"), str) or not kwargs["indent"].strip())
    )


def _stdlib_dumps(obj: Any, **kwargs: Any) -> str:
    """Encode the prepared object using the selected JSONEncoder. / 使用所选 JSONEncoder 编码已准备的对象。"""
    try:
        if _can_use_single_pass(kwargs):
            encoder, _ = _prepare_stdlib_encoding(obj, **{**kwargs, "policy": "native"})
            return _single_pass_null_dumps(obj, encoder)
        encoder, converted = _prepare_stdlib_encoding(obj, **kwargs)
        return encoder.encode(converted)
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
