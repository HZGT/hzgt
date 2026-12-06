# -*- coding: utf-8 -*-
"""类型注解缓存与线程局部栈（core 内部实现）。"""

import threading
from functools import lru_cache
from typing import Any, Dict, Set, get_type_hints


@lru_cache(maxsize=None)
def _cached_type_hints(cls: type) -> Dict[str, Any]:
    """按类缓存 get_type_hints 的结果（类的类型注解在运行期不会变化）。"""
    return get_type_hints(cls)


class _ThreadLocalStack:
    """线程局部的防递归集合（替换原来的类级 set，避免多线程互相干扰）。"""

    def __init__(self):
        self._local = threading.local()

    def _stack(self) -> Set[Any]:
        if not hasattr(self._local, "stack"):
            self._local.stack = set()
        return self._local.stack

    def __contains__(self, item: Any) -> bool:
        return item in self._stack()

    def add(self, item: Any) -> None:
        self._stack().add(item)

    def remove(self, item: Any) -> None:
        self._stack().discard(item)
