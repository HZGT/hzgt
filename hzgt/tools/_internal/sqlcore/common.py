"""SQL 公共定义与字典式入口辅助。

- :class:`JoinType` / :class:`SQLExecutionStatus`：连接类型与执行状态枚举；
- :func:`load_spec`：把 dict / Mapping / JSON 字符串规范化为 dict；
- :func:`ok` / :func:`error`：构造统一的 ``apply`` 返回结构；
- :func:`count_rows`：按返回数据推算条数；
- :func:`select_section`：从配置字典中大小写不敏感地取出指定段。
"""

import json
from collections.abc import Mapping
from enum import Enum
from typing import Any, Dict, Optional, Union


class JoinType(Enum):
    """连接类型枚举"""
    INNER = "INNER JOIN"
    LEFT = "LEFT JOIN"
    RIGHT = "RIGHT JOIN"
    FULL = "FULL JOIN"


class SQLExecutionStatus(Enum):
    """SQL执行状态枚举"""
    SUCCESS = "success"
    ERROR = "error"
    TIMEOUT = "timeout"


def load_spec(spec: Union[str, bytes, bytearray, Mapping]) -> Dict[str, Any]:
    """把 dict / Mapping 或 JSON 字符串规范化为 dict。

    :param spec: ``Mapping``（会浅拷贝为 dict）或 JSON 对象字符串 / 字节串
    :return: 规范化后的字典
    :raises ValueError: 字符串解析结果不是 JSON 对象
    :raises TypeError: 传入类型不受支持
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
    """构造成功返回结构。

    :param action: 本次执行的动作名
    :param data: 返回数据
    :param count: 受影响 / 命中的条数；不适用时为 ``None``
    """
    return {"ok": True, "action": action, "data": data, "count": count, "error": None}


def error(action: str, exc: BaseException) -> Dict[str, Any]:
    """构造失败返回结构。

    :param action: 本次执行的动作名
    :param exc: 捕获到的异常，``str(exc)`` 写入 ``error`` 字段
    """
    return {"ok": False, "action": action, "data": None, "count": None, "error": str(exc)}


def count_rows(data: Any) -> Optional[int]:
    """根据返回数据推算条数：list 取长度，列式字典取首列长度。

    :param data: 查询结果（list、列式字典或其它）
    :return: 推算出的条数；无法推算时返回 ``None``
    """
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
    ``[MQTT]``）构造对象。

    :param data: 完整配置字典
    :param names: 候选段名，按传入顺序匹配第一个命中的字典值
    :return: 命中的子配置字典；未命中时原样返回 ``data``
    """
    wanted = {name.lower() for name in names}
    for key, value in data.items():
        if isinstance(key, str) and key.lower() in wanted and isinstance(value, dict):
            return value
    return data
