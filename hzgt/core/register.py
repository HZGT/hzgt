# -*- coding: utf-8 -*-
"""函数 / 类注册器。

两者都实现 ``collections.abc.Mapping``（不是 ``dict`` 子类），支持按键取值、
遍历 ``keys/values/items``；写入推荐使用 ``register`` / 装饰器以获得校验与
重复注册提示。
"""
import logging
from collections.abc import Mapping


_LOGGER = logging.getLogger("hzgt.register")


class Func_Register(Mapping):
    """函数注册器（``Mapping`` 实现）。"""

    def __init__(self, *args, **kwargs):
        self._dict = {}
        if args:
            self._dict.update(dict(*args))
        if kwargs:
            self._dict.update(kwargs)

    def __call__(self, target):
        return self.register(target)

    def register(self, target):
        """
        将函数添加至注册器中。

        :param target: 可调用对象，或字符串形式的注册名
        :return: 注册后的可调用对象（可直接用作装饰器）
        """

        def add_item(key, value):
            if not callable(value):
                raise ValueError(f'Error: {value} 必须是可调用的!')
            if key in self._dict:
                label = getattr(value, '__name__', repr(value))
                _LOGGER.warning(f'{label} 已存在，将被覆盖!')
            self[key] = value
            return value

        if callable(target):  # 没有给注册名，用函数/类名作为注册名
            return add_item(target.__name__, target)
        # 传入了注册名
        return lambda x: add_item(target, x)

    def __setitem__(self, key, value):
        self._dict[key] = value

    def __getitem__(self, key):
        return self._dict[key]

    def __contains__(self, key):
        return key in self._dict

    def __iter__(self):
        return iter(self._dict)

    def __len__(self):
        return len(self._dict)

    def __str__(self):
        return str(self._dict)

    def keys(self):
        """返回所有已注册名称的视图。"""
        return self._dict.keys()

    def values(self):
        """返回所有已注册可调用对象的视图。"""
        return self._dict.values()

    def items(self):
        """返回 ``(名称, 可调用对象)`` 对的视图。"""
        return self._dict.items()


class Class_Register(Mapping):
    """类注册器（``Mapping`` 实现）。"""

    def __init__(self, registry_name: str, *args, **kwargs):
        self._dict = {}
        if args:
            self._dict.update(dict(*args))
        if kwargs:
            self._dict.update(kwargs)
        self._name = registry_name

    def __setitem__(self, key, value):
        if not callable(value):
            raise ValueError(f'注册器的值必须是可调用的! 值: {value}')
        if key is None:
            key = value.__name__
        if key in self._dict:
            _LOGGER.warning(f"键 {key} 已经在注册器 {self._name} 中，将被覆盖")
        self._dict[key] = value

    def __call__(self, target):
        return self.register(target)

    def register(self, target):
        """注册可调用对象，支持 ``@reg`` 与 ``@reg("alias")`` 两种写法。"""

        def add(key, value):
            self[key] = value
            return value

        if callable(target):
            # @reg.register
            return add(target.__name__, target)
        # @reg.register('alias')
        return lambda x: add(target, x)

    def __getitem__(self, key):
        return self._dict[key]

    def __contains__(self, key):
        return key in self._dict

    def __iter__(self):
        return iter(self._dict)

    def __len__(self):
        return len(self._dict)

    def keys(self):
        """返回所有已注册名称的视图。"""
        return self._dict.keys()

    def values(self):
        """返回所有已注册可调用对象的视图。"""
        return self._dict.values()

    def items(self):
        """返回 ``(名称, 可调用对象)`` 对的视图。"""
        return self._dict.items()
