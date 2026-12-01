"""JSON adapter with stdlib-shaped APIs and orjson-first behavior. / 保留标准库接口风格、优先使用 orjson 的 JSON 适配器。"""

from __future__ import annotations

import json
import math
import re
from dataclasses import fields, is_dataclass
from enum import Enum
from functools import lru_cache
from typing import Any, Union

from ._dependencies import HAS_NUMPY, HAS_ORJSON, orjson
from ._dependencies import np as _np
from .exceptions import CircularReferenceError, JSONDecodeError, JSONEncodeError
from .serializer import (
    NonFinitePolicy,
    UniversalSerializer,
    _EncodingPolicy,
    _non_finite_error,
    _policy_path,
    _stdlib_dumps,
    resolve_non_finite,
)


_SERIALIZER_CONFIG_KEYS = {
    "strict",
    "ignore_unknown",
    "fail_on_circular",
    "use_dict",
}
_ORJSON_SAFE_DUMPS_KWARGS = {"default"}
_ORJSON_SAFE_LOADS_KWARGS = set()
_JSON_BASIC_KEY_TYPES = (str, int, float, bool, type(None))

# @AI: Start at a non-ASCII code point and batch following ASCII characters
# only while the native encoder would leave them unchanged.
_NON_ASCII_RUN = re.compile(r'[^\x00-\x7f][^"\\\x00-\x1f\x7f]*')


def _escape_non_ascii_run(match: re.Match[str]) -> str:
    """Escape a safe run with the native string encoder. / 使用原生字符串编码器批量转义安全区段。"""
    return json.encoder.encode_basestring_ascii(match[0])[1:-1]


def _ensure_ascii_json_text(json_text: str) -> str:
    """Escape non-ASCII JSON text without reparsing it. / 不重新解析 JSON，仅转义非 ASCII 字符。"""
    if json_text.isascii():
        return json_text
    return _NON_ASCII_RUN.sub(_escape_non_ascii_run, json_text)


def _ensure_ascii_json_bytes(json_bytes: bytes) -> bytes:
    """Apply ASCII compatibility to encoded bytes. / 对编码后的字节应用 ASCII 兼容转换。"""
    if json_bytes.isascii():
        return json_bytes
    return _ensure_ascii_json_text(json_bytes.decode("utf-8")).encode("ascii")


def _raise_orjson_parameter_error(function_name: str, parameter_name: str) -> None:
    """Report unsupported options without changing backends. / 报告不支持的参数，不隐式切换后端。"""
    raise TypeError(
        f"{function_name}() does not support parameter '{parameter_name}' with the active orjson backend. "
        f'Use backend="json" for stdlib-compatible handling.'
    )


def _is_json_basic_key(key: Any) -> bool:
    """Check the stdlib-compatible dictionary key types. / 判断标准库兼容的字典键类型。"""
    return isinstance(key, _JSON_BASIC_KEY_TYPES)


def _filter_unsupported_keys(obj: Any, seen: set[int] | None = None) -> Any:
    """Remove unsupported keys before traversing retained values. / 先移除不支持的键，再遍历保留的值。"""
    if not isinstance(obj, (dict, list, tuple)):
        return obj
    seen = set() if seen is None else seen
    identity = id(obj)
    if identity in seen:
        raise CircularReferenceError(obj)
    seen.add(identity)
    try:
        if isinstance(obj, dict):
            return {
                key: _filter_unsupported_keys(value, seen)
                for key, value in obj.items()
                if _is_json_basic_key(key)
            }
        values = [_filter_unsupported_keys(value, seen) for value in obj]
        return tuple(values) if isinstance(obj, tuple) else values
    finally:
        seen.remove(identity)


def _check_null_key_collisions(result: bytes) -> None:
    """Detect duplicate normalized null keys within each object. / 检测每个对象内部归一化后的 null 键冲突。"""
    end = result.rfind(b'"') + 2
    # @AI: A shorter necessary suffix is cheaper to search on long UTF-8
    # strings. Start the exact search at its earliest possible opening quote.
    suffix = result.find(b'null"', 0, end)
    if suffix < 0:
        return
    first = result.find(b'"null":', max(0, suffix - 1), end)
    if first < 0:
        return
    position = result.find(b'"null":', first + 7, end)
    while position >= 0:
        previous = position - 1
        while previous >= 0 and result[previous] in b" \n\r\t":
            previous -= 1
        # A first member cannot duplicate an earlier key in its object.
        # If we cannot prove this for every subsequent hit, keep the parser.
        if previous < 0 or result[previous] != 123:  # ord("{")
            break
        position = result.find(b'"null":', position + 7, end)
    else:
        return

    def check_pairs(pairs: list[tuple[str, Any]]) -> None:
        found = False
        for key, _ in pairs:
            if key == "null":
                if found:
                    raise JSONEncodeError(message='non-finite/null dict key collision: "null"')
                found = True
        # The decoded object is unused; do not rebuild a dictionary.

    json.loads(result, object_pairs_hook=check_pairs)


# Strict validation / 严格数值校验


def _format_validation_path(path: tuple) -> str:
    """Render a linked path only on failure. / 仅在发生异常时构造路径字符串。"""
    segments = []
    while path:
        parent, key, is_index = path
        segments.append((key, is_index))
        path = parent
    result = "$"
    for key, is_index in reversed(segments):
        result = f"{result}[{key}]" if is_index else _policy_path(result, key)
    return result


def _orjson_error_validator(option: int, skipkeys: bool):
    """Validate without replacing native encoding. / 不替换原生编码，仅校验数值。"""
    paths: dict[int, tuple] = {}
    seen: set[int] = set()
    passthrough = bool(option & orjson.OPT_PASSTHROUGH_SUBCLASS)
    non_str_keys = bool(option & orjson.OPT_NON_STR_KEYS)
    np = _np if HAS_NUMPY and option & orjson.OPT_SERIALIZE_NUMPY else None

    def visit_sequence(obj: Any, path: tuple) -> None:
        """Avoid recursive calls and path allocation for finite primitives. / 有限原生标量无需递归调用及路径分配。"""
        for index, value in enumerate(obj):
            kind = type(value)
            if kind is float:
                if not math.isfinite(value):
                    raise _non_finite_error(value, _format_validation_path((path, index, True)))
            elif value is not None and kind not in (str, int, bool):
                visit(value, (path, index, True))

    def visit_mapping(obj: dict, path: tuple) -> None:
        """Validate retained members and native numeric keys. / 校验保留成员及原生数值键。"""
        for key, value in obj.items():
            if type(key) is not str:
                if skipkeys and not _is_json_basic_key(key):
                    continue
                if non_str_keys and (
                    isinstance(key, float)
                    and not math.isfinite(key)
                    or isinstance(key, Enum)
                    and type(key.value) is float
                    and not math.isfinite(key.value)
                ):
                    raise _non_finite_error(
                        key, _format_validation_path((path, key, False)), key=True
                    )
            kind = type(value)
            if kind is float:
                if not math.isfinite(value):
                    raise _non_finite_error(value, _format_validation_path((path, key, False)))
            elif value is not None and kind not in (str, int, bool):
                visit(value, (path, key, False))

    def visit(obj: Any, path: tuple = ()) -> None:
        # 1. Native scalars / 原生标量
        kind = type(obj)
        if obj is None or kind in (str, int, bool):
            return
        if kind is float or isinstance(obj, float) and not passthrough:
            if not math.isfinite(obj):
                raise _non_finite_error(obj, _format_validation_path(path))
            return

        # 2. Native containers bypass expensive type introspection.
        # 原生容器跳过不必要的类型检查。
        mapping = kind is dict
        sequence = kind in (list, tuple)
        dataclass = False
        if not (mapping or sequence):
            # NumPy values retain their original representation. / 保留 NumPy 原始表示。
            if np is not None:
                if kind in (np.float16, np.float32, np.float64):
                    if not np.isfinite(obj):
                        raise _non_finite_error(obj, _format_validation_path(path))
                    return
                if (
                    kind is np.ndarray
                    and obj.flags.c_contiguous
                    and obj.dtype.isnative
                    and obj.ndim > 0
                    and obj.dtype.kind == "f"
                    and obj.dtype.itemsize in (2, 4, 8)
                ):
                    bad = ~np.isfinite(obj)
                    if bad.any():
                        index = np.unravel_index(int(bad.argmax()), obj.shape)
                        value_path = _format_validation_path(path) + "".join(
                            f"[{i}]" for i in index
                        )
                        raise _non_finite_error(obj[index], value_path)
                    return
            if isinstance(obj, Enum):
                visit(obj.value, path)
                return
            mapping = isinstance(obj, dict) and not passthrough
            sequence = isinstance(obj, list) and not passthrough
            dataclass = (
                is_dataclass(obj)
                and not isinstance(obj, type)
                and not option & orjson.OPT_PASSTHROUGH_DATACLASS
            )

        # 3. Defer unsupported objects to the actual encoder callback.
        # 不支持的对象交由实际编码器回调处理。
        if not (mapping or sequence or dataclass):
            paths.setdefault(id(obj), path)
            return

        # 4. Active ancestry and container dispatch / 当前递归路径及容器分派
        identity = id(obj)
        if identity in seen:
            raise CircularReferenceError(obj, _format_validation_path(path))
        seen.add(identity)
        try:
            if mapping:
                visit_mapping(obj, path)
            elif sequence:
                visit_sequence(obj, path)
            else:
                for field in fields(obj):
                    visit(getattr(obj, field.name), (path, field.name, False))
        finally:
            seen.remove(identity)

    return visit, paths


def _is_default_json_encoder(cls: Any) -> bool:
    """Check whether the standard encoder is requested. / 判断是否使用标准编码器。"""
    return cls is None or cls is json.JSONEncoder


def _is_default_json_decoder(cls: Any) -> bool:
    """Check whether the standard decoder is requested. / 判断是否使用标准解码器。"""
    return cls is None or cls is json.JSONDecoder


def _validate_orjson_dumps_parameters(
    *,
    skipkeys: bool,
    check_circular: bool,
    cls: Any,
    indent: Any,
    separators: Any,
    sort_keys: bool,
    extra_kwargs: dict[str, Any],
) -> int:
    option = 0
    if not _is_default_json_encoder(cls):
        _raise_orjson_parameter_error("dumps", "cls")
    if indent is not None:
        if indent == 2:
            option |= getattr(orjson, "OPT_INDENT_2", 0)
        else:
            _raise_orjson_parameter_error("dumps", "indent")
    if separators is not None and separators != (",", ":"):
        _raise_orjson_parameter_error("dumps", "separators")
    if sort_keys:
        option |= getattr(orjson, "OPT_SORT_KEYS", 0)
    unsupported_keys = [key for key in extra_kwargs if key not in _ORJSON_SAFE_DUMPS_KWARGS]
    if unsupported_keys:
        _raise_orjson_parameter_error("dumps", unsupported_keys[0])
    return option


def _validate_orjson_loads_parameters(
    *,
    cls: Any,
    object_hook: Any,
    parse_float: Any,
    parse_int: Any,
    parse_constant: Any,
    object_pairs_hook: Any,
    extra_kwargs: dict[str, Any],
) -> None:
    if not _is_default_json_decoder(cls):
        _raise_orjson_parameter_error("loads", "cls")
    if object_hook is not None or parse_float is not None or parse_int is not None:
        parameter_name = (
            "object_hook"
            if object_hook is not None
            else "parse_float"
            if parse_float is not None
            else "parse_int"
        )
        _raise_orjson_parameter_error("loads", parameter_name)
    if parse_constant is not None or object_pairs_hook is not None:
        parameter_name = "parse_constant" if parse_constant is not None else "object_pairs_hook"
        _raise_orjson_parameter_error("loads", parameter_name)
    unsupported_keys = [key for key in extra_kwargs if key not in _ORJSON_SAFE_LOADS_KWARGS]
    if unsupported_keys:
        _raise_orjson_parameter_error("loads", unsupported_keys[0])


class JSONAdapter:
    """Adapter preserving stdlib-style APIs with optional orjson acceleration. / 保留标准库接口风格，并支持 orjson 加速的适配器。"""

    def __init__(
        self,
        backend: str | None = None,
        use_builtin: bool = True,
        **kwargs: Any,
    ) -> None:
        """Initialize backend and serializer configuration. / 初始化后端及序列化器配置。"""
        if backend is None or backend == "auto":
            self._backend = "auto"
        elif backend == "json":
            self._backend = "json"
        elif backend == "orjson":
            if not HAS_ORJSON:
                raise RuntimeError("orjson is not installed")
            self._backend = "orjson"
        else:
            raise ValueError(f"Unsupported backend: {backend}")

        self._ensure_str = kwargs.pop("ensure_str", None)
        self._use_builtin = use_builtin
        self._serializer = UniversalSerializer(**kwargs)
        self._non_finite = self._serializer.non_finite
        self._orjson_option = 0
        if HAS_ORJSON and self._use_builtin:
            for opt_name in [
                "OPT_SERIALIZE_DATETIME",
                "OPT_NON_STR_KEYS",
                "OPT_SERIALIZE_NUMPY",
            ]:
                self._orjson_option |= getattr(orjson, opt_name, 0)

    def dumps(
        self,
        obj: Any,
        *,
        skipkeys: bool = False,
        ensure_ascii: bool = True,
        check_circular: bool = True,
        cls: Any = None,
        indent: int | str | None = None,
        separators: tuple[str, str] | None = None,
        default: Any = None,
        sort_keys: bool = False,
        ensure_str: bool = True,
        option: int | None = None,
        non_finite: NonFinitePolicy | None = None,
        allow_nan: bool | None = None,
        **kwargs: Any,
    ) -> Union[str, bytes]:
        """Encode with the selected backend and per-call numeric policy. / 使用所选后端及调用级数值策略编码。"""
        policy = (
            self._non_finite
            if non_finite is None and allow_nan is None
            else resolve_non_finite(non_finite, allow_nan, self._non_finite)
        )
        ensure_str = self._ensure_str if self._ensure_str is not None else ensure_str
        try:
            use_orjson = HAS_ORJSON and self._backend != "json"
            # Select the compatible encoder before any object is visited.
            # 编码前一次性选择兼容后端；不遍历对象，也不重试回调。
            stdlib_fallback = use_orjson and (
                policy == "native"
                or (indent is not None and indent != 2 and self._backend == "auto")
            )
            if stdlib_fallback and option:
                reason = "allow_nan=True" if policy == "native" else "indent"
                raise JSONEncodeError(
                    message=f"{reason} uses stdlib and cannot preserve orjson option flags"
                )
            if use_orjson and not stdlib_fallback:
                if (
                    policy == "null"
                    and not skipkeys
                    and cls in (None, json.JSONEncoder)
                    and indent is None
                    and not sort_keys
                    and not kwargs
                    and (separators is None or separators == (",", ":"))
                ):
                    effective_option = (
                        self._orjson_option if option is None else option | self._orjson_option
                    )
                    result = orjson.dumps(
                        obj,
                        default=self._serializer.default if default is None else default,
                        option=effective_option,
                    )
                    if effective_option & orjson.OPT_NON_STR_KEYS:
                        _check_null_key_collisions(result)
                    if ensure_ascii and not result.isascii():
                        text = _ensure_ascii_json_text(result.decode("utf-8"))
                        return text if ensure_str else text.encode("ascii")
                    return result.decode("utf-8") if ensure_str else result
                validated_option = _validate_orjson_dumps_parameters(
                    skipkeys=skipkeys,
                    check_circular=check_circular,
                    cls=cls,
                    indent=indent,
                    separators=separators,
                    sort_keys=sort_keys,
                    extra_kwargs=kwargs,
                )
                serialized_obj = _filter_unsupported_keys(obj) if skipkeys else obj
                result = self._orjson_dumps(
                    serialized_obj,
                    default=default,
                    option=validated_option if option is None else (option | validated_option),
                    policy=policy,
                    skipkeys=skipkeys,
                    **kwargs,
                )
                if ensure_ascii and not result.isascii():
                    text = _ensure_ascii_json_text(result.decode("utf-8"))
                    return text if ensure_str else text.encode("ascii")
            else:
                result = _stdlib_dumps(
                    obj,
                    policy=policy,
                    fallback=self._serializer.default,
                    skipkeys=skipkeys,
                    ensure_ascii=ensure_ascii,
                    check_circular=check_circular,
                    cls=cls,
                    indent=indent,
                    separators=separators,
                    default=default,
                    sort_keys=sort_keys,
                    **kwargs,
                )

            if stdlib_fallback and not ensure_str:
                return result.encode("utf-8")
            if ensure_str and isinstance(result, bytes):
                return result.decode("utf-8")
            return result
        except (JSONEncodeError, CircularReferenceError):
            raise
        except (TypeError, ValueError, RecursionError) as exc:
            raise JSONEncodeError(obj, str(exc)) from exc

    def _orjson_dumps(
        self,
        obj: Any,
        *,
        default: Any,
        option: int | None,
        policy: _EncodingPolicy,
        skipkeys: bool,
        **kwargs: Any,
    ) -> bytes:
        """Encode using native orjson options and the effective default callback. / 使用 orjson 原生参数及有效 default 回调编码。"""
        effective_option = self._orjson_option if option is None else (option | self._orjson_option)
        effective_default = self._serializer.default if default is None else default
        failure: JSONEncodeError | None = None
        # Strict checks retain native option dispatch; null/native use orjson directly.
        # 严格检查保留原生 option 分派；null/native 模式直接使用 orjson。
        if policy == "error":
            visit, paths = _orjson_error_validator(effective_option, skipkeys)
            visit(obj)

            def checked_default(value: Any) -> Any:
                nonlocal failure
                # Validate the callback result, not a substitute conversion.
                # 校验用户回调的实际结果，不以其他类型转换替代。
                converted = effective_default(value)
                if skipkeys:
                    converted = _filter_unsupported_keys(converted)
                try:
                    visit(converted, paths.get(id(value), ()))
                except JSONEncodeError as exc:
                    failure = exc
                    raise
                return converted

            callback = checked_default
        elif skipkeys:

            def callback(value: Any) -> Any:
                return _filter_unsupported_keys(effective_default(value))
        else:
            callback = effective_default
        try:
            result = orjson.dumps(obj, default=callback, option=effective_option, **kwargs)
        except orjson.JSONEncodeError:
            # Preserve the original policy error and path across the backend boundary.
            # 跨后端边界保留原始策略异常及位置路径。
            if failure is not None:
                raise failure from None
            raise
        if effective_option & orjson.OPT_NON_STR_KEYS:
            _check_null_key_collisions(result)
        return result

    def dump(
        self,
        obj: Any,
        fp: Any,
        *,
        skipkeys: bool = False,
        ensure_ascii: bool = True,
        check_circular: bool = True,
        cls: Any = None,
        indent: int | str | None = None,
        separators: tuple[str, str] | None = None,
        default: Any = None,
        sort_keys: bool = False,
        option: int | None = None,
        non_finite: NonFinitePolicy | None = None,
        allow_nan: bool | None = None,
        **kwargs: Any,
    ) -> None:
        """Write the selected backend output to a text or binary stream. / 将所选后端的输出写入文本或二进制流。"""
        result = self.dumps(
            obj,
            skipkeys=skipkeys,
            ensure_ascii=ensure_ascii,
            check_circular=check_circular,
            cls=cls,
            indent=indent,
            separators=separators,
            default=default,
            sort_keys=sort_keys,
            ensure_str=False,
            option=option,
            non_finite=non_finite,
            allow_nan=allow_nan,
            **kwargs,
        )
        if isinstance(result, str):
            fp.write(result)
            return
        try:
            fp.write(result)
        except TypeError:
            fp.write(result.decode("utf-8"))

    def loads(
        self,
        s: Union[str, bytes, bytearray],
        *,
        cls: Any = None,
        object_hook: Any = None,
        parse_float: Any = None,
        parse_int: Any = None,
        parse_constant: Any = None,
        object_pairs_hook: Any = None,
        **kwargs: Any,
    ) -> Any:
        """Decode with the selected backend and supported parsing options. / 使用所选后端及受支持的解析参数解码。"""
        try:
            if HAS_ORJSON and self._backend != "json":
                if (
                    cls is not None
                    or object_hook is not None
                    or parse_float is not None
                    or parse_int is not None
                    or parse_constant is not None
                    or object_pairs_hook is not None
                    or kwargs
                ):
                    _validate_orjson_loads_parameters(
                        cls=cls,
                        object_hook=object_hook,
                        parse_float=parse_float,
                        parse_int=parse_int,
                        parse_constant=parse_constant,
                        object_pairs_hook=object_pairs_hook,
                        extra_kwargs=kwargs,
                    )
                return orjson.loads(s)
            return json.loads(
                s,
                cls=cls,
                object_hook=object_hook,
                parse_float=parse_float,
                parse_int=parse_int,
                parse_constant=parse_constant,
                object_pairs_hook=object_pairs_hook,
                **kwargs,
            )
        except (
            json.JSONDecodeError,
            getattr(orjson, "JSONDecodeError", json.JSONDecodeError),
        ) as exc:
            raise JSONDecodeError(
                str(exc), getattr(exc, "doc", ""), getattr(exc, "pos", 0)
            ) from exc

    def load(
        self,
        fp: Any,
        *,
        cls: Any = None,
        object_hook: Any = None,
        parse_float: Any = None,
        parse_int: Any = None,
        parse_constant: Any = None,
        object_pairs_hook: Any = None,
        **kwargs: Any,
    ) -> Any:
        """Read and decode JSON from a stream. / 从流读取并解码 JSON。"""
        return self.loads(
            fp.read(),
            cls=cls,
            object_hook=object_hook,
            parse_float=parse_float,
            parse_int=parse_int,
            parse_constant=parse_constant,
            object_pairs_hook=object_pairs_hook,
            **kwargs,
        )


@lru_cache(maxsize=32)
def _create_adapter(
    backend: str,
    use_builtin: bool,
    config_items: tuple[tuple[str, Any], ...],
) -> JSONAdapter:
    return JSONAdapter(backend=backend, use_builtin=use_builtin, **dict(config_items))


_DEFAULT_ADAPTER = JSONAdapter(backend="auto")


def _extract_serializer_config(kwargs: dict[str, Any]) -> dict[str, Any]:
    """Separate serializer configuration from encoder options. / 将序列化器配置与编码器参数分离。"""
    config: dict[str, Any] = {}
    for key in _SERIALIZER_CONFIG_KEYS:
        if key in kwargs:
            config[key] = kwargs.pop(key)
    return config


def _get_adapter(
    *,
    backend: str = "auto",
    use_builtin: bool = True,
    config: dict[str, Any] | None = None,
) -> JSONAdapter:
    if backend == "auto" and use_builtin and not config:
        return _DEFAULT_ADAPTER
    try:
        config_items = tuple(sorted(config.items())) if config else ()
        return _create_adapter(backend, use_builtin, config_items)
    except (TypeError, AttributeError):
        return JSONAdapter(backend=backend, use_builtin=use_builtin, **(config or {}))


def dumps(
    obj: Any,
    *,
    skipkeys: bool = False,
    ensure_ascii: bool = True,
    check_circular: bool = True,
    cls: Any = None,
    indent: int | str | None = None,
    separators: tuple[str, str] | None = None,
    default: Any = None,
    sort_keys: bool = False,
    backend: str = "auto",
    use_builtin: bool = True,
    ensure_str: bool = True,
    option: int | None = None,
    non_finite: NonFinitePolicy | None = None,
    allow_nan: bool | None = None,
    **kwargs: Any,
) -> str | bytes:
    """Serialize an object with stdlib-style options. / 使用标准库风格参数序列化对象。"""
    if (
        backend == "auto"
        and use_builtin
        and not kwargs
        and skipkeys is False
        and check_circular is True
        and cls is None
        and indent is None
        and separators is None
        and default is None
        and sort_keys is False
        and option is None
        and non_finite is None
        and allow_nan is None
    ):
        return _DEFAULT_ADAPTER.dumps(obj, ensure_ascii=ensure_ascii, ensure_str=ensure_str)
    serializer_config = _extract_serializer_config(kwargs) if kwargs else None
    adapter = _get_adapter(backend=backend, use_builtin=use_builtin, config=serializer_config)
    return adapter.dumps(
        obj,
        skipkeys=skipkeys,
        ensure_ascii=ensure_ascii,
        check_circular=check_circular,
        cls=cls,
        indent=indent,
        separators=separators,
        default=default,
        sort_keys=sort_keys,
        ensure_str=ensure_str,
        option=option,
        non_finite=non_finite,
        allow_nan=allow_nan,
        **kwargs,
    )


def dump(
    obj: Any,
    fp: Any,
    *,
    skipkeys: bool = False,
    ensure_ascii: bool = True,
    check_circular: bool = True,
    cls: Any = None,
    indent: int | str | None = None,
    separators: tuple[str, str] | None = None,
    default: Any = None,
    sort_keys: bool = False,
    backend: str = "auto",
    use_builtin: bool = True,
    option: int | None = None,
    non_finite: NonFinitePolicy | None = None,
    allow_nan: bool | None = None,
    **kwargs: Any,
) -> None:
    """Serialize an object to a stream. / 将对象序列化至流。"""
    serializer_config = _extract_serializer_config(kwargs) if kwargs else None
    adapter = _get_adapter(backend=backend, use_builtin=use_builtin, config=serializer_config)
    adapter.dump(
        obj,
        fp,
        skipkeys=skipkeys,
        ensure_ascii=ensure_ascii,
        check_circular=check_circular,
        cls=cls,
        indent=indent,
        separators=separators,
        default=default,
        sort_keys=sort_keys,
        option=option,
        non_finite=non_finite,
        allow_nan=allow_nan,
        **kwargs,
    )


def loads(
    s: Union[str, bytes, bytearray],
    *,
    cls: Any = None,
    object_hook: Any = None,
    parse_float: Any = None,
    parse_int: Any = None,
    parse_constant: Any = None,
    object_pairs_hook: Any = None,
    backend: str = "auto",
    use_builtin: bool = True,
    **kwargs: Any,
) -> Any:
    """Deserialize JSON text or bytes. / 反序列化 JSON 文本或字节。"""
    if (
        backend == "auto"
        and use_builtin
        and not kwargs
        and cls is None
        and object_hook is None
        and parse_float is None
        and parse_int is None
        and parse_constant is None
        and object_pairs_hook is None
    ):
        return _DEFAULT_ADAPTER.loads(s)
    adapter = _get_adapter(backend=backend, use_builtin=use_builtin)
    return adapter.loads(
        s,
        cls=cls,
        object_hook=object_hook,
        parse_float=parse_float,
        parse_int=parse_int,
        parse_constant=parse_constant,
        object_pairs_hook=object_pairs_hook,
        **kwargs,
    )


def load(
    fp: Any,
    *,
    cls: Any = None,
    object_hook: Any = None,
    parse_float: Any = None,
    parse_int: Any = None,
    parse_constant: Any = None,
    object_pairs_hook: Any = None,
    backend: str = "auto",
    use_builtin: bool = True,
    **kwargs: Any,
) -> Any:
    """Deserialize JSON from a stream. / 从流反序列化 JSON。"""
    adapter = _get_adapter(backend=backend, use_builtin=use_builtin)
    return adapter.load(
        fp,
        cls=cls,
        object_hook=object_hook,
        parse_float=parse_float,
        parse_int=parse_int,
        parse_constant=parse_constant,
        object_pairs_hook=object_pairs_hook,
        **kwargs,
    )
