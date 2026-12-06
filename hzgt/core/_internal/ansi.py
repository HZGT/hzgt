# -*- coding: utf-8 -*-
"""ANSI 控制序列与控制台初始化（core 内部实现）。

集中封装光标定位、清屏清行、光标显隐、备用屏幕、窗口标题等控制序列，
以及 Windows 控制台 VT 模式与 stdout 重绑定；底层消费
:data:`hzgt.core._internal.constants.ANSI`。
"""

import os
import sys

from .constants import ANSI


# ============================================================
# 控制台初始化
# ============================================================

def _get_console_handle(k32):
    """拿一个可用于 SetConsoleMode 的控制台句柄（不走 msvcrt）。"""
    # 优先标准输出句柄
    try:
        h = k32.GetStdHandle(-11)  # STD_OUTPUT_HANDLE
        if h and h != -1:
            return h
    except Exception:
        pass
    # 再直接打开 CONOUT$ 设备
    try:
        GENERIC_RW = 0x80000000 | 0x40000000
        SHARE_RW = 0x00000001 | 0x00000002
        OPEN_EXISTING = 3
        h = k32.CreateFileW("CONOUT$", GENERIC_RW, SHARE_RW, None, OPEN_EXISTING, 0, None)
        if h and h != -1:
            return h
    except Exception:
        pass
    return None


def _enable_ansi():
    """Windows 下开启 VT 转义处理 + 切 UTF-8 代码页；其它平台空操作。"""
    if os.name != "nt":
        return
    try:
        import ctypes
        k32 = ctypes.windll.kernel32
    except Exception:
        return
    ENABLE_VIRTUAL_TERMINAL_PROCESSING = 0x0004
    try:
        k32.SetConsoleOutputCP(65001)
        k32.SetConsoleCP(65001)
    except Exception:
        pass
    h = _get_console_handle(k32)
    if not h:
        return
    try:
        mode = ctypes.c_uint32()
        if k32.GetConsoleMode(h, ctypes.byref(mode)):
            k32.SetConsoleMode(h, mode.value | ENABLE_VIRTUAL_TERMINAL_PROCESSING)
    except Exception:
        pass


def _rebind_console():
    """stdout 被 IDE / 重定向 / 管道抓走时，尝试重新绑定到真实控制台。"""
    try:
        if sys.stdout.isatty():
            return
    except Exception:
        pass
    try:
        if os.name == "nt":
            sys.stdout = open("CONOUT$", "w", encoding="utf-8", buffering=1)
        else:
            sys.stdout = open("/dev/tty", "w", buffering=1)
    except Exception as e:
        print(f"[warn] rebind console failed: {e}", file=sys.__stderr__)


def _ansi_len(text, i):
    """text[i] 若是 ANSI 序列开头，返回该序列长度；否则返回 0。"""
    if i >= len(text) or text[i] != _esc_char():
        return 0
    n = len(text)
    j = i + 1
    if j < n and text[j] == "[":
        j += 1
        while j < n and not ("\x40" <= text[j] <= "\x7e"):
            j += 1
        return (j + 1) - i
    if j < n and text[j] in "()":
        return min(3, n - i)
    if j < n:
        return 2
    return 1


# ============================================================
# 控制序列构造
# ============================================================

def _esc_char() -> str:
    """ANSI 转义起始字符（单字符 ESC）。"""
    return ANSI["ESC"]


def _reset_seq() -> str:
    """重置所有 SGR 属性（颜色/样式归位）。"""
    return ANSI["RESET"]


def _cursor_to_seq(row, col) -> str:
    """光标定位到 (row, col)，1-based。"""
    return ANSI["CURSOR_TO"].format(row, col)


def _clear_screen_seq() -> str:
    """清整屏并把光标归位到左上角。"""
    return ANSI["CLEAR_SCREEN"]


def _clear_line_seq() -> str:
    """清除当前整行。"""
    return ANSI["CLEAR_LINE"]


def _clear_to_eol_seq() -> str:
    """清除光标位置到行尾。"""
    return ANSI["CLEAR_TO_EOL"]


def _hide_cursor_seq() -> str:
    """隐藏光标。"""
    return ANSI["HIDE_CURSOR"]


def _show_cursor_seq() -> str:
    """显示光标。"""
    return ANSI["SHOW_CURSOR"]


def _alt_screen_on_seq() -> str:
    """进入备用屏幕缓冲区。"""
    return ANSI["ALT_SCREEN_ON"]


def _alt_screen_off_seq() -> str:
    """退出备用屏幕缓冲区，恢复原屏幕。"""
    return ANSI["ALT_SCREEN_OFF"]


def _save_cursor_seq() -> str:
    """保存当前光标位置。"""
    return ANSI["SAVE_CURSOR"]


def _restore_cursor_seq() -> str:
    """恢复上次保存的光标位置。"""
    return ANSI["RESTORE_CURSOR"]


def _set_title_seq(title: str) -> str:
    """构造设置终端窗口标题的 OSC 0 序列。
    """
    return ANSI["SET_TITLE"].replace("{}", title, 1)
