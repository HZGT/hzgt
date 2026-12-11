# -*- coding: utf-8 -*-
"""MQTT 消息封装与字典转换（hzgt.net 内部实现）。"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Dict, Optional, TYPE_CHECKING

if TYPE_CHECKING:
    from paho.mqtt.properties import Properties


@dataclass
class MqttMessage:
    """
    MQTT 消息封装类, 支持索引访问、迭代和字符串表示.
    """
    topic: str
    payload: bytes
    qos: int
    retain: bool
    properties: Dict[str, Any]          # 存储所有 MQTT 5.0 属性(键为属性名, 值为对应类型的值)
    raw_properties: Optional[Properties] = None  # 原始 Properties 对象(仅 V5 有效)
    timestamp: float = field(default_factory=time.time)

    # 索引/解包顺序: 0->topic, 1->payload, 2->qos, 3->retain, 4->properties, 5->timestamp
    _FIELDS = ('topic', 'payload', 'qos', 'retain', 'properties', 'timestamp')

    # ---------- 索引访问 ----------
    def __getitem__(self, index: int):
        if not isinstance(index, int) or index < 0 or index >= len(self._FIELDS):
            raise IndexError(f"Index 的值应为 0-5, 但 Index 为 {index}")
        return getattr(self, self._FIELDS[index])

    def __len__(self) -> int:
        return len(self._FIELDS)

    # ---------- 迭代器(支持解包和循环)----------
    def __iter__(self):
        for field_name in self._FIELDS:
            yield getattr(self, field_name)

    def as_tuple(self) -> tuple:
        """返回 6 元组视图 (topic, payload, qos, retain, properties, timestamp)."""
        return tuple(self)

    # ---------- 字符串表示 ----------
    def __str__(self) -> str:
        return (f"MqttMessage(topic={self.topic!r}, payload={self.payload!r}, "
                f"qos={self.qos}, retain={self.retain}, "
                f"properties={self.properties}, timestamp={self.timestamp:.3f})")


def _message_to_dict(message: "MqttMessage") -> Dict[str, Any]:
    """把 MqttMessage 转换为可 JSON 序列化的字典（payload 按 utf-8 解码）。"""
    payload = message.payload
    if isinstance(payload, (bytes, bytearray)):
        payload = payload.decode("utf-8", errors="replace")
    return {
        "topic": message.topic,
        "payload": payload,
        "qos": message.qos,
        "retain": message.retain,
        "properties": message.properties,
        "timestamp": message.timestamp,
    }


def _messages_to_dict(result):
    """把 getdata 的四种返回形态递归转换为字典/列表。"""
    if result is None:
        return None
    if isinstance(result, MqttMessage):
        return _message_to_dict(result)
    if isinstance(result, list):
        return [_message_to_dict(item) for item in result]
    if isinstance(result, dict):
        return {topic: [_message_to_dict(item) for item in items]
                for topic, items in result.items()}
    return result
