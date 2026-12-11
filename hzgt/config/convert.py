"""配置值类型转换。

对外提供 :func:`convert_value`：把环境变量/``.env`` 中的字符串按目标类型
转换，支持 ``List/Dict/Set/Tuple/Union/Optional``、``ConditionalDefault``、
``AutoConfig`` 子类与普通自定义类。:class:`~hzgt.config.autoconfig.AutoConfig`
内部也复用它，因此可以独立用于自定义配置加载器。
"""

import inspect
import json
import types
from typing import (
    Any,
    Dict,
    List,
    Set,
    Tuple,
    Type,
    Union,
    get_args,
    get_origin,
)

from ..core._internal.reflect import _ThreadLocalStack

__all__ = ["ConditionalDefault", "convert_value"]

_TO_BOOL_TRUE = ("true", "t", "yes", "y", "1", "on")
_TO_BOOL_FALSE = ("false", "f", "no", "n", "0", "off")

# 用于检测类型转换循环引用（线程局部，避免并发误报）
_CONVERSION_STACK = _ThreadLocalStack()


class ConditionalDefault:
    """根据环境变量值决定使用的默认值包装器。

    参数为若干 ``(condition, default_value)`` 元组：``condition`` 可以是
    具体值或接收环境变量值的可调用对象；``default_value`` 可以是静态值或
    无参可调用对象。

    示例::

        ConditionalDefault(
            ("0", "默认值1"),
            (None, "默认值2"),
            (lambda x: x == "", "空字符串时的默认值"),
        )
    """

    def __init__(self, *conditions):
        self.conditions = list(conditions)

    def get_value(self, env_value: Any) -> Any:
        """按顺序匹配条件，返回对应的默认值；未命中时原样返回环境变量值。"""
        for condition, default_value in self.conditions:
            if callable(condition):
                try:
                    matched = condition(env_value)
                except Exception as exc:
                    raise ValueError(f"条件判断失败: {exc}") from exc
            else:
                matched = env_value == condition
            if matched:
                return default_value() if callable(default_value) else default_value
        return env_value

    def __repr__(self) -> str:
        return f"ConditionalDefault({', '.join(str(c) for c in self.conditions)})"


def convert_value(value: Any, target_type: Type, env_value: Any = None) -> Any:
    """把 ``value`` 转换为 ``target_type``。

    :param value: 待转换的值（通常是环境变量字符串或配置默认值）
    :param target_type: 目标类型，支持泛型与 ``Union``
    :param env_value: 环境变量原始值，供 ``ConditionalDefault`` 判断条件
    :return: 转换后的值
    :raises ValueError: 值无法转换为目标类型
    :raises RecursionError: 检测到类型转换循环引用
    """
    conversion_key = (id(value), str(target_type))
    if conversion_key in _CONVERSION_STACK:
        raise RecursionError(f"检测到类型转换的循环引用: {value} -> {target_type}")

    _CONVERSION_STACK.add(conversion_key)
    try:
        return _convert(value, target_type, env_value)
    finally:
        _CONVERSION_STACK.remove(conversion_key)


def _convert(value: Any, target_type: Type, env_value: Any) -> Any:
    """``convert_value`` 的实际转换逻辑（可递归调用）。"""
    if isinstance(value, ConditionalDefault):
        raw_value = value.get_value(env_value if env_value is not None else value)
        return convert_value(raw_value, target_type, env_value)

    origin_type = get_origin(target_type)
    # 仅对具体类使用 isinstance；List[int]/Union 等泛型不能直接 isinstance
    if origin_type is None and isinstance(target_type, type) and isinstance(value, target_type):
        return value

    origin_type = origin_type or target_type

    if origin_type is Union or origin_type is types.UnionType:
        return _convert_union(value, target_type, env_value)
    if origin_type in (list, List):
        return _convert_list(value, target_type, env_value)
    if origin_type in (tuple, Tuple):
        return _convert_tuple(value, target_type, env_value)
    if origin_type in (set, Set):
        return _convert_set(value, target_type, env_value)
    if origin_type is dict or origin_type is Dict:
        return _convert_dict(value, target_type, env_value)

    if target_type is str:
        return str(value)
    if target_type is int:
        try:
            return int(value)
        except ValueError:
            if isinstance(value, str) and value.lower() in ("true", "false"):
                return 1 if value.lower() == "true" else 0
            raise ValueError(f"无法将 '{value}' 转换为 int 类型") from None
    if target_type is float:
        return float(value)
    if target_type is bool:
        if isinstance(value, str):
            if value.lower() in _TO_BOOL_TRUE:
                return True
            if value.lower() in _TO_BOOL_FALSE:
                return False
            raise ValueError(f"无法将字符串 '{value}' 转换为 bool 类型")
        return bool(value)

    if inspect.isclass(target_type):
        if getattr(target_type, "_auto_config_cls", False):
            return _convert_auto_config(target_type, value)
        return _convert_custom_class(target_type, value)

    try:
        return target_type(value)
    except (ValueError, TypeError):
        type_name = getattr(target_type, "__name__", target_type)
        raise ValueError(f"无法将 '{value}' 转换为 {type_name} 类型") from None


def _convert_union(value: Any, target_type: Type, env_value: Any) -> Any:
    """转换 ``Union[...]`` / ``Optional[...]``。"""
    args = get_args(target_type)
    if value is None and type(None) in args:
        return None
    for arg in (arg for arg in args if arg is not type(None)):
        try:
            return convert_value(value, arg, env_value)
        except (ValueError, TypeError):
            continue
    raise ValueError(f"无法将 '{value}' 转换为任意 {target_type} 类型")


def _json_items(value: Any) -> Any:
    """尝试把字符串解析为 JSON；失败返回 ``None``。"""
    try:
        return json.loads(value)
    except json.JSONDecodeError:
        return None


def _convert_list(value: Any, target_type: Type, env_value: Any) -> List[Any]:
    """转换 ``List[T]``，字符串支持 JSON 数组或逗号分隔。"""
    item_type = get_args(target_type)[0]
    if isinstance(value, str):
        items = _json_items(value)
        if isinstance(items, list):
            return [convert_value(item, item_type, env_value) for item in items]
        return [convert_value(item.strip(), item_type, env_value) for item in value.split(',')]
    if isinstance(value, (list, tuple)):
        return [convert_value(item, item_type, env_value) for item in value]
    raise ValueError(f"无法将 '{value}' 转换为 {target_type} 类型")


def _convert_tuple(value: Any, target_type: Type, env_value: Any) -> Tuple[Any, ...]:
    """转换 ``Tuple[...]``，处理定长与 ``Tuple[T, ...]`` 两种形式。"""
    args = get_args(target_type)
    variadic = len(args) == 2 and args[1] is Ellipsis
    if isinstance(value, str):
        items = _json_items(value)
        if not isinstance(items, list):
            items = [item.strip() for item in value.split(',')]
        return _build_tuple(items, args, variadic, env_value)
    if isinstance(value, (list, tuple)):
        return _build_tuple(list(value), args, variadic, env_value)
    raise ValueError(f"无法将 '{value}' 转换为 {target_type} 类型")


def _build_tuple(items: List[Any], args: tuple, variadic: bool, env_value: Any) -> Tuple[Any, ...]:
    """按 ``Tuple`` 的类型参数构造元组。"""
    if variadic:
        return tuple(convert_value(item, args[0], env_value) for item in items)
    if len(items) != len(args):
        raise ValueError(f"元组长度不匹配：期望 {len(args)}，得到 {len(items)}")
    return tuple(convert_value(item, arg, env_value) for item, arg in zip(items, args))


def _convert_set(value: Any, target_type: Type, env_value: Any) -> Set[Any]:
    """转换 ``Set[T]``，字符串支持 JSON 数组或逗号分隔。"""
    item_type = get_args(target_type)[0]
    if isinstance(value, str):
        items = _json_items(value)
        if isinstance(items, list):
            return {convert_value(item, item_type, env_value) for item in items}
        return {convert_value(item.strip(), item_type, env_value) for item in value.split(',')}
    if isinstance(value, (list, tuple, set)):
        return {convert_value(item, item_type, env_value) for item in value}
    raise ValueError(f"无法将 '{value}' 转换为 {target_type} 类型")


def _convert_dict(value: Any, target_type: Type, env_value: Any) -> Dict[Any, Any]:
    """转换 ``Dict[K, V]``，字符串按 JSON 对象解析。"""
    if isinstance(value, str):
        dict_value = _json_items(value)
        if not isinstance(dict_value, dict):
            raise ValueError("无法解析为字典")
        return _convert_dict_items(dict_value, target_type, env_value)
    if isinstance(value, dict):
        return _convert_dict_items(value, target_type, env_value)
    raise ValueError(f"无法将 '{value}' 转换为 {target_type} 类型")


def _convert_dict_items(value: Dict[Any, Any], target_type: Type, env_value: Any) -> Dict[Any, Any]:
    """按 ``Dict[K, V]`` 的键值类型转换字典项。"""
    type_args = get_args(target_type)
    if len(type_args) != 2:
        return dict(value)
    key_type, val_type = type_args
    return {
        convert_value(key, key_type, env_value): convert_value(val, val_type, env_value)
        for key, val in value.items()
    }


def _convert_auto_config(target_type: Type, value: Any) -> Any:
    """用字典或 JSON 字符串构造嵌套的 ``AutoConfig`` 子类。"""
    if isinstance(value, dict):
        return target_type(env_override=False, **value)
    if isinstance(value, str):
        try:
            dict_value = json.loads(value)
        except json.JSONDecodeError:
            raise ValueError(
                f"无法将字符串解析为字典，无法初始化 {target_type.__name__}") from None
        if isinstance(dict_value, dict):
            return target_type(env_override=False, **dict_value)
        raise ValueError(
            f"JSON 值 '{dict_value}' 不是字典类型，无法初始化 {target_type.__name__}")
    try:
        return target_type(value)
    except Exception as exc:
        raise ValueError(f"无法初始化类 {target_type.__name__}: {exc}") from None


def _convert_custom_class(target_type: Type, value: Any) -> Any:
    """转换普通自定义类：支持 JSON 字符串、字典与单值构造。"""
    if isinstance(value, str):
        stripped = value.strip()
        if stripped.startswith('{') and stripped.endswith('}'):
            try:
                dict_value = json.loads(value)
            except json.JSONDecodeError:
                dict_value = None
            if isinstance(dict_value, dict):
                return _construct_class(target_type, dict_value)
        try:
            return target_type(value)
        except Exception as exc:
            raise ValueError(f"无法初始化类 {target_type.__name__}: {exc}") from None
    if isinstance(value, dict):
        try:
            return _construct_class(target_type, value)
        except Exception as exc:
            raise ValueError(f"无法初始化类 {target_type.__name__}: {exc}") from None
    try:
        return target_type(value)
    except Exception:
        raise ValueError(f"无法将 '{value}' 转换为 {target_type.__name__} 实例") from None


def _construct_class(target_type: Type, data: Dict[str, Any]) -> Any:
    """按构造函数签名用字典初始化自定义类，必要时退回位置参数。"""
    signature = inspect.signature(target_type.__init__)
    params = list(signature.parameters.values())
    if params and params[0].name == 'self':
        params = params[1:]
    if not all(p.kind == inspect.Parameter.POSITIONAL_OR_KEYWORD for p in params):
        return target_type(**data)
    try:
        return target_type(**data)
    except TypeError:
        values = []
        for param in params:
            if param.name not in data:
                raise ValueError(
                    f"缺少初始化 {target_type.__name__} 所需的参数 '{param.name}'") from None
            values.append(data[param.name])
        return target_type(*values)
