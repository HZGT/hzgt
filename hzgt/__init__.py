"""hzgt：数据库、MQTT、FTP、邮件等工具集合。

对外导出 ``version`` 与 ``pic`` / ``restrop`` 等基础能力；
具体功能模块位于 :mod:`hzgt.tools` 与 :mod:`hzgt.core`。
"""
# 版本
from .__version import __version__

version = __version__

# core（ipss 依赖 psutil，psutil 为常规依赖，直接导入）
from .core import (pic, restrop,
                   bitconv, getfsize, ensure_file, ensure_suffix, truncate_fname,
                   gettime, vargs, dual_support,
                   set_log,
                   getip, get_server_urls,
                   ConditionalDefault, AutoConfig,
                   is_admin, run_cmd, TerminalCanvas,
                   )


__all__ = [
    "version",
    "pic", "restrop",
    "bitconv", "getfsize", "ensure_file", "ensure_suffix", "truncate_fname",
    "gettime", "vargs", "dual_support",
    "set_log",
    "getip", "get_server_urls",
    "ConditionalDefault", "AutoConfig",
    "is_admin", "run_cmd", "TerminalCanvas",
]
