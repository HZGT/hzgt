# -*- coding: utf-8 -*-
"""tools 包内部实现。

本包存放文件服务器页面资源与 MQTT 消息类型；SQL 内核见 ``sqlcore``。
不属于对外公开 API；对外能力请从 :mod:`hzgt.tools` 或各功能模块导入。

本 ``__init__`` 汇总这些内部辅助，tools 内部可以直接这样导入::

    from ._internal import _list2ul_li, MqttMessage

导出内容（参数与返回值详见各函数 docstring）：

- 文件服务器资源：``_ul_li_css(ico_base64)`` 返回目录页 CSS；
  ``_ul_li_js()`` 返回目录页 JS；``_list2ul_li(titlepath, path, pathlist)``
  把目录条目渲染为 HTML；``_convert_favicon_to_base64()`` 返回 favicon
  的 base64 字符串。
- MQTT 消息：``MqttMessage`` 消息数据类；``_message_to_dict(message)``
  与 ``_messages_to_dict(messages)`` 转换为字典，便于日志/JSON 输出。
"""

from .fileserver_assets import (
    _convert_favicon_to_base64,
    _list2ul_li,
    _ul_li_css,
    _ul_li_js,
)
from .mqtt_types import MqttMessage, _message_to_dict, _messages_to_dict

__all__ = [
    "_ul_li_css", "_ul_li_js", "_list2ul_li", "_convert_favicon_to_base64",
    "MqttMessage", "_message_to_dict", "_messages_to_dict",
]
