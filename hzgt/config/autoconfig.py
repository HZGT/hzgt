# -*- coding: utf-8 -*-
"""基于类型注解的环境变量配置加载。

子类声明带注解的类属性即可自动读取环境变量，并按注解转换类型
（含 ``List/Dict/Union/Optional`` 与嵌套 ``AutoConfig``）。

环境读取与类型转换分别位于 :mod:`hzgt.config.env` 与
:mod:`hzgt.config.convert`，需要自定义配置来源时可单独复用。
"""

import re
from collections.abc import Mapping
from typing import Any, Dict, Iterator, Type, TypeVar

from ..core._internal.reflect import _cached_type_hints
from .convert import ConditionalDefault, convert_value
from .env import load_env, read_env

T = TypeVar('T', bound='AutoConfig')

__all__ = ["AutoConfig", "ConditionalDefault"]


class AutoConfig(Mapping):
    """基础类，用于从环境变量自动读取配置值。

    继承此类的子类可以定义带有类型注解的类属性，这些属性会自动从环境变量中读取值。
    如果为属性提供了默认值且环境变量不存在，则使用默认值。
    根据类型注解，会自动将环境变量的字符串值转换为对应类型，包括自定义类类型。

    实例同时具备只读的字典语义：``**cfg`` 可展开为关键字参数，
    ``cfg["KEY"]`` 按配置项名取值，``keys()`` / ``items()`` / ``values()`` /
    ``len()`` / ``in`` / ``get()`` 均可用；键名与属性名一致（区分大小写）。

    示例:

        >>> class ConfigModel(AutoConfig):
        >>>     OPENAI_API_KEY: str
        >>>     OPENAI_API_BASE: str = "https://api.siliconflow.cn/v1"
        >>>
        >>> config = ConfigModel()  # 会自动从环境变量读取值
        >>> print(config.OPENAI_API_KEY)
        >>> print(config.OPENAI_API_BASE)

        >>> class DatabaseConfig(AutoConfig):
        >>>     HOST: str = "localhost"
        >>>     PORT: int = 5432
        >>>     USERNAME: str
        >>>     PASSWORD: str
        >>>
        >>> class AppConfig(AutoConfig):
        >>>     DEBUG: bool = False
        >>>     DB_CONFIG: DatabaseConfig
    """

    # 供 convert_value 判断是否为 AutoConfig 子类，避免循环导入
    _auto_config_cls = True

    # 敏感词
    __SENSITIVE_WORDS = {
        "access", "api_key", "auth", "cert", "credential",
        "encryption_key", "password", "password_hash", "password_salt",
        "passwd", "private", "pwd", "salt", "secret", "session_token",
        "ssh", "token", "token_type", "refresh_token", "key"
    }

    def __new__(cls: Type[T], envpath: str = None, env_override: bool = True, **kwargs) -> T:
        """
        创建类的新实例，从环境变量或提供的参数中读取值。

        Args:
            envpath: .env路径
            env_override: 为 True 时环境变量覆盖 kwargs；为 False 时忽略环境变量，
                只使用 kwargs 与类默认值
            **kwargs: 提供给实例的初始值

        Returns:
            类的新实例

        Raises:
            ValueError: 如果必需的属性没有值，或者类型转换失败
        """
        load_env(envpath)
        instance = super().__new__(cls)
        for name, value in cls._resolve_fields(env_override, kwargs).items():
            setattr(instance, name, value)
        return instance

    @classmethod
    def _resolve_fields(cls, env_override: bool, kwargs: Dict[str, Any]) -> Dict[str, Any]:
        """按类型注解解析所有公开字段的最终值。"""
        resolved = {}
        for name, field_type in _cached_type_hints(cls).items():
            if name.startswith('_'):
                continue
            resolved[name] = cls._resolve_field(name, field_type, env_override, kwargs)
        return resolved

    @classmethod
    def _resolve_field(cls, name: str, field_type: Type, env_override: bool,
                       kwargs: Dict[str, Any]) -> Any:
        """解析单个字段：环境变量 > 关键字参数 > 默认值。"""
        default_value = getattr(cls, name, None) if hasattr(cls, name) else None
        has_default = hasattr(cls, name)
        env_value = read_env(name) if env_override else None
        is_env_empty = env_value is None or env_value == ""

        if env_value is not None and not is_env_empty:
            return cls._value_from_env(name, field_type, env_value, default_value)

        if name in kwargs:
            kwarg_value = kwargs[name]
            try:
                return convert_value(kwarg_value, field_type, None)
            except Exception as exc:
                raise ValueError(
                    f"参数 '{name}' 的值 '{kwarg_value}' 无法转换为类型 {field_type}: {exc}") from None

        if has_default:
            return cls._value_from_default(name, field_type, default_value, env_value)

        raise ValueError(f"属性 '{name}' 未设置且没有默认值")

    @classmethod
    def _value_from_env(cls, name: str, field_type: Type, env_value: str,
                        default_value: Any) -> Any:
        """环境变量存在时，按优先级完成类型转换。"""
        if isinstance(default_value, ConditionalDefault):
            try:
                raw_value = default_value.get_value(env_value)
                # 条件命中时用替换值，否则继续使用原始环境变量值
                source = raw_value if raw_value != env_value else env_value
                return convert_value(source, field_type, env_value)
            except Exception as exc:
                raise ValueError(
                    f"环境变量 '{name}' 的 ConditionalDefault 处理失败: {exc}") from None
        try:
            return convert_value(env_value, field_type, env_value)
        except Exception as exc:
            raise ValueError(
                f"环境变量 '{name}' 的值无法转换为类型 {field_type}: {exc}") from None

    @classmethod
    def _value_from_default(cls, name: str, field_type: Type, default_value: Any,
                            env_value: str) -> Any:
        """使用类属性默认值；``ConditionalDefault`` 会先按环境变量值取默认值。"""
        if not isinstance(default_value, ConditionalDefault):
            return default_value
        try:
            raw_value = default_value.get_value(env_value)
            return convert_value(raw_value, field_type, env_value)
        except Exception as exc:
            type_name = getattr(field_type, '__name__', field_type)
            raise ValueError(f"'{name}'值 无法转换为类型 {type_name}: {exc}") from None

    @classmethod
    def _convert_value(cls, value: Any, target_type: Type, env_value: Any = None) -> Any:
        """兼容旧接口，内部转发到 :func:`hzgt.config.convert.convert_value`。"""
        return convert_value(value, target_type, env_value)

    # ------------------ 只读字典语义（Mapping） ------------------

    def _config_items(self) -> Dict[str, Any]:
        """返回实例上已转换的配置项（不含下划线开头的内部字段）。"""
        return {key: value for key, value in self.__dict__.items() if not key.startswith('_')}

    def __getitem__(self, key: str) -> Any:
        """按配置项名取值；缺失键抛 ``KeyError``，消息中带键名。"""
        if not isinstance(key, str) or key.startswith('_'):
            raise KeyError(f"配置项 '{key}' 不存在")
        try:
            return self.__dict__[key]
        except KeyError:
            raise KeyError(f"配置项 '{key}' 不存在") from None

    def __getattr__(self, name: str) -> Any:
        """属性不存在时抛 ``AttributeError``，消息中带属性名。"""
        # 下划线开头的是内部/协议属性，保持标准 AttributeError 语义。
        if name.startswith('_'):
            raise AttributeError(name)
        raise AttributeError(f"配置项 '{name}' 不存在")

    def __iter__(self) -> Iterator[str]:
        return iter(self._config_items())

    def __len__(self) -> int:
        return len(self._config_items())

    def _is_sensitive_key(self, key: str) -> bool:
        """按「词」判断字段名是否敏感。

        例如 ``api_key`` / ``password_hash`` 命中，而 ``authority`` / ``monkey`` 不会被误判。
        """
        lowered = key.lower()
        if lowered in self.__SENSITIVE_WORDS:
            return True
        tokens = [token for token in re.split(r"[^a-z0-9]+", lowered) if token]
        return any(token in self.__SENSITIVE_WORDS for token in tokens)

    def __repr__(self) -> str:
        """返回模型的字符串表示形式"""
        attrs = []
        for key, value in self.__dict__.items():
            if not key.startswith('_'):
                # 对敏感信息（如API密钥）进行掩码处理
                if self._is_sensitive_key(key):
                    if isinstance(value, str) and len(value) > 10:
                        masked_value = value[:4] + '*' * 4 + value[-2:]
                    else:
                        masked_value = '****'
                    attrs.append(f"{key}='{masked_value}'")
                else:
                    attrs.append(f"{key}={repr(value)}")
        return f"{self.__class__.__name__}({', '.join(attrs)})"
