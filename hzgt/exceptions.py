# -*- coding: utf-8 -*-
"""hzgt 统一异常体系。

所有异常都继承自 :class:`HzgtError`，同时按领域继承对应的内置异常
（如 ``RuntimeError``），便于按领域或按内置类型捕获。
"""


class HzgtError(Exception):
    """hzgt 所有自定义异常的基类。"""


class SQLExecutionError(HzgtError, RuntimeError):
    """数据库连接 / SQL 执行失败。"""


class CommandError(HzgtError, RuntimeError):
    """外部命令执行失败（非零返回码）。"""


class FtpError(HzgtError, RuntimeError):
    """FTP 客户端/服务端操作失败。"""


class MqttError(HzgtError, RuntimeError):
    """MQTT 连接或收发消息失败。"""
