# -*- coding: utf-8 -*-
"""包级常量与 ANSI 样式表（core 内部实现）。

运行期信息同时提供 import 快照常量与动态函数；``STYLE`` 为只读映射，
避免外部意外修改全局样式。本模块仅作为 core 内部实现，不对外公开。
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
#
# 键的设计：fore / back 里同时存在两套键，指向同一批 ANSI 码——
#   · 别名键（0-17）      ：便于记忆，0-7 基础色、9 默认色、10-17 亮色
#   · 原始 ANSI 键（30-37 / 39 / 90-97 等）：直接写码值也能用，方便从别处抄代码
# 两套键的值完全相同，所以 restrop(f=1) 与 restrop(f=31) 输出一致。
#
# 刻意不收录 8 / 38 / 48：
#   38 与 48 只是“扩展色入口”，后面必须跟 ";5;n"（256 色）或 ";2;r;g;b"（真彩色）
#   才构成合法序列，单独作为 f/b 使用会拼出 \033[38m 这类未定义行为。
#   扩展色请走 restrop 的 f256 / frgb（背景用 b256 / brgb）。
STYLE: Mapping[str, Mapping[int, int]] = MappingProxyType({
    'mode': MappingProxyType({  # 显示模式：键即 SGR 码值
        0: 0,  # 默认（无样式）
        1: 1,  # 粗体 / 高亮
        2: 2,  # 弱化（暗色）
        3: 3,  # 斜体（部分终端支持）
        4: 4,  # 下划线
        5: 5,  # 缓慢闪烁（shell 有效，未广泛支持）
        6: 6,  # 快速闪烁（shell 有效，未广泛支持）
        7: 7,  # 反白显示（前景背景互换）
        8: 8,  # 前景隐藏（shell 有效，未广泛支持）
        9: 9,  # 删除线
        21: 21,  # 双下划线（部分终端支持）
        51: 51,  # Framed：文本周围绘制边框
        52: 52,  # Encircled：文本周围绘制圆圈
        53: 53,  # Overlined：上划线
        54: 54,  # Not framed or encircled：关闭 51/52
        55: 55,  # Not overlined：关闭 53
    }),

    'fore': MappingProxyType({  # 前景色（字体颜色）
        # —— 别名键 ——
        0: 30,  # 别名 0  → ANSI 30 黑
        1: 31,  # 别名 1  → ANSI 31 红
        2: 32,  # 别名 2  → ANSI 32 绿
        3: 33,  # 别名 3  → ANSI 33 黄
        4: 34,  # 别名 4  → ANSI 34 蓝
        5: 35,  # 别名 5  → ANSI 35 紫红
        6: 36,  # 别名 6  → ANSI 36 青蓝
        7: 37,  # 别名 7  → ANSI 37 灰白
        9: 39,  # 别名 9  → ANSI 39 默认前景色
        10: 90,  # 别名 10 → ANSI 90 亮黑 / 深灰
        11: 91,  # 别名 11 → ANSI 91 亮红
        12: 92,  # 别名 12 → ANSI 92 亮绿
        13: 93,  # 别名 13 → ANSI 93 亮黄
        14: 94,  # 别名 14 → ANSI 94 亮蓝
        15: 95,  # 别名 15 → ANSI 95 亮紫
        16: 96,  # 别名 16 → ANSI 96 亮青
        17: 97,  # 别名 17 → ANSI 97 亮白
        # —— 原始 ANSI 码值键（值与键相同）——
        30: 30,  # 黑
        31: 31,  # 红
        32: 32,  # 绿
        33: 33,  # 黄
        34: 34,  # 蓝
        35: 35,  # 紫红
        36: 36,  # 青蓝
        37: 37,  # 灰白
        39: 39,  # 默认前景色
        90: 90,  # 亮黑 / 深灰
        91: 91,  # 亮红
        92: 92,  # 亮绿
        93: 93,  # 亮黄
        94: 94,  # 亮蓝
        95: 95,  # 亮紫
        96: 96,  # 亮青
        97: 97,  # 亮白
    }),

    'back': MappingProxyType({  # 背景色
        # —— 别名键 ——
        0: 40,  # 别名 0  → ANSI 40 黑
        1: 41,  # 别名 1  → ANSI 41 红
        2: 42,  # 别名 2  → ANSI 42 绿
        3: 43,  # 别名 3  → ANSI 43 黄
        4: 44,  # 别名 4  → ANSI 44 蓝
        5: 45,  # 别名 5  → ANSI 45 紫红
        6: 46,  # 别名 6  → ANSI 46 青蓝
        7: 47,  # 别名 7  → ANSI 47 灰白
        9: 49,  # 别名 9  → ANSI 49 默认背景色
        10: 100,  # 别名 10 → ANSI 100 亮黑 / 深灰
        11: 101,  # 别名 11 → ANSI 101 亮红
        12: 102,  # 别名 12 → ANSI 102 亮绿
        13: 103,  # 别名 13 → ANSI 103 亮黄
        14: 104,  # 别名 14 → ANSI 104 亮蓝
        15: 105,  # 别名 15 → ANSI 105 亮紫
        16: 106,  # 别名 16 → ANSI 106 亮青
        17: 107,  # 别名 17 → ANSI 107 亮白
        # —— 原始 ANSI 码值键（值与键相同）——
        40: 40,  # 黑
        41: 41,  # 红
        42: 42,  # 绿
        43: 43,  # 黄
        44: 44,  # 蓝
        45: 45,  # 紫红
        46: 46,  # 青蓝
        47: 47,  # 灰白
        49: 49,  # 默认背景色
        100: 100,  # 亮黑 / 深灰
        101: 101,  # 亮红
        102: 102,  # 亮绿
        103: 103,  # 亮黄
        104: 104,  # 亮蓝
        105: 105,  # 亮紫
        106: 106,  # 亮青
        107: 107,  # 亮白
    }),

    'end': MappingProxyType({
        0: 0,  # 收尾码：\033[0m，重置所有样式
    }),
})

# 只读映射：ANSI 控制序列常量。
# 颜色/显示样式请走 hzgt.core.strop.restrop（它内部消费 STYLE），
# 这里只放 restrop 不覆盖的「控制序列」——光标定位、清屏清行、光标显隐、
# 备用屏幕、保存/恢复光标、窗口标题等。含 {} 的为模板，需 .format(...) 后使用。
ANSI: Mapping[str, str] = MappingProxyType({
    'ESC': '\033',  # 转义起始字符
    'CSI': '\033[',  # 控制序列引入符（Control Sequence Introducer）
    'RESET': '\033[0m',  # 重置所有 SGR 属性（颜色/样式归位）
    'CURSOR_TO': '\033[{};{}H',  # 光标定位到 (row, col)，1-based，需 .format(row, col)
    'CLEAR_SCREEN': '\033[2J\033[H',  # 清屏并把光标归位到左上角
    'CLEAR_LINE': '\033[2K',  # 清除当前整行
    'CLEAR_TO_EOL': '\033[K',  # 清除光标位置到行尾
    'HIDE_CURSOR': '\033[?25l',  # 隐藏光标
    'SHOW_CURSOR': '\033[?25h',  # 显示光标
    'ALT_SCREEN_ON': '\033[?1049h',  # 进入备用屏幕缓冲区
    'ALT_SCREEN_OFF': '\033[?1049l',  # 退出备用屏幕缓冲区，恢复原屏幕
    'SAVE_CURSOR': '\033[s',  # 保存当前光标位置
    'RESTORE_CURSOR': '\033[u',  # 恢复上次保存的光标位置
    'SET_TITLE': '\033]0;{}\007',  # 设置终端窗口标题（OSC 0），需 .format(title)
})

__all__ = [
    "get_current_username", "get_platform", "get_python_version",
    "get_system_default_encoding", "get_default_encoding",
    "CURRENT_SYSTEM_DEFAULT_ENCODING", "DEFAULT_ENCODING",
    "PLATFORM", "CURRENT_USERNAME", "PYTHON_VERSION",
    "LOG_LEVEL", "STYLE", "ANSI",
]
