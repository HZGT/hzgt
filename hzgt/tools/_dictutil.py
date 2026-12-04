# -*- coding: utf-8 -*-
"""字典 / JSON 式调用的公共辅助。

为数据库与 MQTT 等入口提供统一的「传一个字典就能操作」的协议：
- :func:`load_spec` 接受 dict / Mapping 或 JSON 字符串；
- :func:`ok` / :func:`error` 统一返回结构；
- :func:`count_rows` 统一推算受影响/命中的条数。
"""
import json
from collections.abc import Mapping
from typing import Any, Dict, Optional, Union


def load_spec(spec: Union[str, bytes, bytearray, Mapping]) -> Dict[str, Any]:
    """把 dict / Mapping 或 JSON 字符串规范化为 dict。

    ``Mapping`` 分支让 ``AutoConfig`` 等只读映射可以直接传给
    ``from_dict`` / ``from_json`` / ``open`` / ``apply`` 等入口。
    """
    if isinstance(spec, Mapping):
        return dict(spec)
    if isinstance(spec, (str, bytes, bytearray)):
        data = json.loads(spec)
        if not isinstance(data, dict):
            raise ValueError("spec 必须是 JSON 对象")
        return data
    raise TypeError(f"spec 必须是 dict / Mapping 或 JSON 字符串, 得到 {type(spec).__name__}")


def ok(action: str, data: Any = None, count: Optional[int] = None) -> Dict[str, Any]:
    """构造成功返回结构。"""
    return {"ok": True, "action": action, "data": data, "count": count, "error": None}


def error(action: str, exc: BaseException) -> Dict[str, Any]:
    """构造失败返回结构。"""
    return {"ok": False, "action": action, "data": None, "count": None, "error": str(exc)}


def count_rows(data: Any) -> Optional[int]:
    """根据返回数据推算条数：list 取长度，列式字典取首列长度。"""
    if isinstance(data, list):
        return len(data)
    if isinstance(data, dict):
        if data and all(isinstance(v, list) for v in data.values()):
            return len(next(iter(data.values())))
        return len(data)
    return None


def select_section(data: Dict[str, Any], *names: str) -> Dict[str, Any]:
    """从配置字典中按段名取子配置，段名大小写不敏感。

    便于直接使用 ``readini()`` 的结果（如 ``[MYSQL]``、``[PGSQL]``、
    ``[MQTT]``）构造对象；未命中时原样返回 ``data``。
    """
    wanted = {name.lower() for name in names}
    for key, value in data.items():
        if isinstance(key, str) and key.lower() in wanted and isinstance(value, dict):
            return value
    return data
