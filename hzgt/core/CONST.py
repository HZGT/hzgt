# -*- coding: utf-8 -*-
"""包级常量与 ANSI 样式表。

运行期信息同时提供 import 快照常量与动态函数；``STYLE`` 为只读映射，
避免外部意外修改全局样式。
"""

import getpass
import locale
import logging
import sys
from types import MappingProxyType
from typing import Mapping


# ---------- 运行期信息（函数形式，便于测试/模拟时动态取值） ----------
def get_current_username() -> str:
    """返回当前登录用户名。"""
    return getpass.getuser()


def get_platform() -> str:
    """返回操作系统类型（``sys.platform``）。"""
    return sys.platform


def get_python_version() -> tuple:
    """返回 Python 版本三元组 ``(major, minor, micro)``。"""
    return sys.version_info[:3]


def get_system_default_encoding() -> str:
    """返回 Python 解释器的默认字符编码。"""
    return sys.getdefaultencoding()


def get_default_encoding() -> str:
    """返回用户设定的系统首选编码。"""
    return locale.getpreferredencoding()


CURRENT_SYSTEM_DEFAULT_ENCODING: str = get_system_default_encoding()  # 当前系统所使用的默认字符编码
DEFAULT_ENCODING: str = get_default_encoding()  # 获取用户设定的系统默认编码

PLATFORM: str = get_platform()  # 获取操作系统类型
CURRENT_USERNAME: str = get_current_username()  # 获取当前用户名
PYTHON_VERSION: tuple = get_python_version()  # 获取python的版本

LOG_LEVEL: dict = {
    "debug": logging.DEBUG,
    "info": logging.INFO,
    "warning": logging.WARNING,
    "error": logging.ERROR,
    "critical": logging.CRITICAL
}

# 只读映射：外部不能再意外修改全局样式表
STYLE: Mapping[str, Mapping[int, int]] = MappingProxyType({
    'mode': MappingProxyType({  # 显示模式
        0: 0,  # 默认设置
        1: 1,  # 粗体高亮
        2: 2,  # 弱化
        3: 3,  # 斜体
        4: 4,  # 下划线
        5: 5,  # 闪烁(慢速)
        6: 6,  # 闪烁(快速)
        7: 7,  # 反白显示
        8: 8,  # 前景隐藏
        9: 9,  # 删除线
        21: 21,  # 双下划线
        52: 52,  # 外边框
        53: 53,  # 上划线
    }),

    'fore': MappingProxyType({  # 前景色
        0: 30,  # 黑色
        1: 31,  # 红色
        2: 32,  # 绿色
        3: 33,  # 黄色
        4: 34,  # 蓝色
        5: 35,  # 紫红色
        6: 36,  # 青蓝色
        7: 37,  # 灰白色
        8: 38,  # 设置颜色模式
        9: 39,  # 默认字体颜色
    }),

    'back': MappingProxyType({  # 背景
        0: 40,  # 黑色
        1: 41,  # 红色
        2: 42,  # 绿色
        3: 43,  # 黄色
        4: 44,  # 蓝色
        5: 45,  # 紫红色
        6: 46,  # 青蓝色
        7: 47,  # 灰白色
        8: 48,  # 设置颜色模式
        9: 49,  # 默认字体颜色
        }),

    'end':
        MappingProxyType({
            0: 0,
        }),
})

# 只读映射：ANSI 控制序列常量。
# 颜色/显示样式请走 hzgt.core.strop.restrop（它内部消费 STYLE），
# 这里只放 restrop 不覆盖的「控制序列」——光标定位、清屏清行、光标显隐、
# 备用屏幕、保存/恢复光标、窗口标题等。含 {} 的为模板，需 .format(...) 后使用。
ANSI: Mapping[str, str] = MappingProxyType({
    'ESC': '\033',                # 转义起始字符
    'CSI': '\033[',               # 控制序列引入符（Control Sequence Introducer）
    'RESET': '\033[0m',           # 重置所有 SGR 属性（颜色/样式归位）
    'CURSOR_TO': '\033[{};{}H',   # 光标定位到 (row, col)，1-based，需 .format(row, col)
    'CLEAR_SCREEN': '\033[2J\033[H',  # 清屏并把光标归位到左上角
    'CLEAR_LINE': '\033[2K',      # 清除当前整行
    'CLEAR_TO_EOL': '\033[K',     # 清除光标位置到行尾
    'HIDE_CURSOR': '\033[?25l',   # 隐藏光标
    'SHOW_CURSOR': '\033[?25h',   # 显示光标
    'ALT_SCREEN_ON': '\033[?1049h',   # 进入备用屏幕缓冲区
    'ALT_SCREEN_OFF': '\033[?1049l',  # 退出备用屏幕缓冲区，恢复原屏幕
    'SAVE_CURSOR': '\033[s',      # 保存当前光标位置
    'RESTORE_CURSOR': '\033[u',   # 恢复上次保存的光标位置
    'SET_TITLE': '\033]0;{}\007', # 设置终端窗口标题（OSC 0），需 .format(title)
})
