# -*- coding: utf-8 -*-
"""ANSI 终端画布：在屏幕任意位置刷新文本，复刻面板/TUI 效果。

ANSI 相关代码统一走两条路线，不在本文件硬编码 ``\\033[...]`` 字面量：

* 颜色 / 显示样式（粗体、反色、前景背景色、RGB） → :func:`hzgt.core.strop.restrop`
* 控制序列（光标定位、清屏清行、光标显隐、备用屏幕、窗口标题等）
  → 由本模块的 ``_xxx_seq()`` 私有函数集中封装，底层消费
    :data:`hzgt.core.CONST.ANSI`；调用方只接触语义方法（如 :meth:`set_title`），
    不直接下标 ``ANSI``，以集中维护并规避 ``.format`` 的花括号解析风险。

本文件结构：
    ┌─ 私有工具         _get_console_handle / _enable_ansi / _rebind_console / _ansi_len
    ├─ 控制序列构造      _xxx_seq()  ← 唯一直接访问 CONST.ANSI 的区域
    └─ 主类             TerminalCanvas   ← 所有能力集中在这里

Demo 通过命令行运行（必须在系统终端里跑，不要在 IDE 的 Run/Output 窗口里跑）::

    hzgt demos terminal              # 跑 demo
    hzgt demos terminal --diagnose   # 只看环境诊断

按 Ctrl+C 退出。不依赖 msvcrt，Windows 下走纯 ctypes + kernel32。
"""

import os
import sys
import time
import shutil
import unicodedata
from datetime import datetime

from .CONST import ANSI
from .strop import restrop


# ============================================================
# 私有工具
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
# 控制序列构造 —— 本文件唯一直接访问 CONST.ANSI 的区域
# 调用方一律走下面的语义函数，禁止散落 ANSI["..."] 字面量，
# 以便集中维护、并把 .format 的花括号解析风险关在这一层。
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

    用 ``str.replace`` 替换模板里的 ``{}`` 占位（仅替换第 1 处，即模板占位），
    而不是 ``str.format``：后者会把标题中的 ``{`` / ``}`` / ``:`` 当成字段名
    或格式说明符解析，含花括号的标题会抛错或输出错乱；``replace`` 则把标题
    原样写入，花括号保留为字面量。
    """
    return ANSI["SET_TITLE"].replace("{}", title, 1)


# ============================================================
# 主类：TerminalCanvas
# ============================================================

class TerminalCanvas:
    """
    ANSI 终端画布。

    设计要点：
        1. 构造即初始化终端环境（auto_init=True），无需手动 setup。
        2. 所有"绘制"（put / put_row / hline / box / clear_* 等）只进内存缓冲，
           由 render() 一次性 write + flush，避免闪烁。
        3. 光标移动 / 保存恢复也走缓冲，和绘制顺序保持一致。
        4. write_raw() 是唯一"立即输出"的方法，用于 OSC（如设置窗口标题）。

    颜色不硬编码（走 :func:`restrop`）；控制序列由本模块 ``_xxx_seq()`` 集中封装
    （内部消费 :data:`ANSI`），对外暴露 :meth:`set_title` 等语义方法。
    """

    # ---------- 构造与环境 ----------
    def __init__(self, stream=None, hide_cursor=True, alt_screen=False, auto_init=True):
        """
        :param stream:      输出流；默认 sys.stdout
        :param hide_cursor: 进入画布时隐藏光标
        :param alt_screen:  使用备用屏幕（with 退出时恢复原屏幕）
        :param auto_init:   构造时自动调用 init_environment()
        """
        if auto_init:
            # 必须先初始化环境（可能 rebind sys.stdout），再取默认 stream
            TerminalCanvas.init_environment()

        self.stream = stream if stream is not None else sys.stdout
        try:
            self._is_tty = bool(self.stream.isatty())
        except Exception:
            self._is_tty = False

        self.hide_cursor = hide_cursor
        self.alt_screen  = alt_screen
        self._buf        = []          # 双缓冲

    @staticmethod
    def init_environment():
        """
        一键初始化终端环境：
            1) stdout 不是真实终端时，尝试重新绑定到控制台
            2) Windows 下开启 VT 转义 + 切 UTF-8 代码页
        """
        _rebind_console()
        _enable_ansi()

    @staticmethod
    def diagnose():
        """打印环境诊断信息（Python 版本、isatty、句柄、VT 模式、代码页等）。"""
        print("=" * 60)
        print("环境诊断")
        print("=" * 60)
        print(f"sys.version            : {sys.version.split()[0]}")
        print(f"sys.executable         : {sys.executable}")
        print(f"os.name                : {os.name}")
        print(f"sys.platform           : {sys.platform}")
        try:
            print(f"sys.stdout.isatty()    : {sys.stdout.isatty()}")
        except Exception as e:
            print(f"sys.stdout.isatty()    : <error> {e}")
        print(f"sys.stdout             : {sys.stdout!r}")

        if os.name == "nt":
            try:
                import ctypes
                k32 = ctypes.windll.kernel32
                print(f"GetStdHandle(-11)      : {k32.GetStdHandle(-11)}")
                h = _get_console_handle(k32)
                print(f"_get_console_handle    : {h}")
                if h:
                    mode = ctypes.c_uint32()
                    ok = k32.GetConsoleMode(h, ctypes.byref(mode))
                    print(f"GetConsoleMode         : ok={bool(ok)} mode=0x{mode.value:08X}")
                    print(f"VT(0x0004) enabled     : {bool(mode.value & 0x0004)}")
                print(f"GetConsoleOutputCP     : {k32.GetConsoleOutputCP()}")
            except Exception as e:
                print(f"[nt] ctypes probe error: {e!r}")

        print("=" * 60)

    @property
    def is_tty(self):
        """当前输出流是否真实终端。"""
        return self._is_tty

    # ---------- 尺寸与文本工具 ----------
    def size(self):
        """返回 (rows, cols)。"""
        try:
            ts = shutil.get_terminal_size()
            return ts.lines, ts.columns
        except Exception:
            return 24, 80

    @staticmethod
    def display_width(text):
        """字符串在终端中占多少列（中文/全角=2，ANSI 序列=0）。"""
        width = 0
        i, n = 0, len(text)
        while i < n:
            step = _ansi_len(text, i)
            if step:
                i += step
                continue
            ch = text[i]
            if unicodedata.combining(ch):
                i += 1
                continue
            width += 2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1
            i += 1
        return width

    @staticmethod
    def fit(text, width):
        """
        按显示宽度截断 + 补空格，末尾统一追加 ANSI RESET，
        保证不折行、不残留、不泄色。
        """
        w = TerminalCanvas.display_width(text)
        if w <= width:
            return text + " " * (width - w) + _reset_seq()

        out, cur = [], 0
        i, n = 0, len(text)
        while i < n:
            step = _ansi_len(text, i)
            if step:
                out.append(text[i:i + step])
                i += step
                continue
            ch = text[i]
            cw = 0 if unicodedata.combining(ch) else (
                2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1
            )
            if cur + cw > width:
                break
            out.append(ch)
            cur += cw
            i += 1
        out.append(_reset_seq())
        return "".join(out)

    # ---------- 上下文管理 ----------
    def __enter__(self):
        if not self.is_tty:
            return self
        if self.alt_screen:
            self._write(_alt_screen_on_seq() + _clear_screen_seq())
        if self.hide_cursor:
            self._write(_hide_cursor_seq())
        return self

    def __exit__(self, *exc_info):
        if not self.is_tty:
            return
        if self.hide_cursor:
            self._write(_show_cursor_seq())
        if self.alt_screen:
            self._write(_alt_screen_off_seq())

    # ---------- 绘图（进缓冲） ----------
    def put(self, row, col, text="", clear_line=True):
        """在 (row, col) 写文本，1-based。clear_line=True 时清掉到行尾的残留。"""
        if not self.is_tty:
            return
        self._buf.append(_cursor_to_seq(row, col))
        self._buf.append(text)
        if clear_line:
            self._buf.append(_clear_to_eol_seq())

    def put_row(self, row, text="", clear_line=True):
        """从 (row, 1) 整行写。"""
        self.put(row, 1, text, clear_line)

    def put_center(self, row, text=""):
        """水平居中写。注意：不清行，如需清行请先 clear_row()。"""
        _, cols = self.size()
        w = self.display_width(text)
        if w > cols:
            text = self.fit(text, cols)
            w = cols
        col = max(1, (cols - w) // 2 + 1)
        self.put(row, col, text, clear_line=False)

    def put_right(self, row, text=""):
        """右对齐写。注意：不清行，如需清行请先 clear_row()。"""
        _, cols = self.size()
        w = self.display_width(text)
        if w > cols:
            text = self.fit(text, cols)
            w = cols
        col = max(1, cols - w + 1)
        self.put(row, col, text, clear_line=False)

    def hline(self, row, char="─", clear_line=True):
        """整行画一条横线（char 需为单列宽字符）。"""
        _, cols = self.size()
        cw = max(1, self.display_width(char))
        n = max(1, cols // cw)
        self.put_row(row, char * n, clear_line=clear_line)

    def box(self, row, col, height, width, title=""):
        """画矩形框，可带标题。位置为左上角，height/width 含边框。"""
        if not self.is_tty or height < 2 or width < 2:
            return
        inner_w = width - 2
        top = "┌" + "─" * inner_w + "┐"
        if title:
            label = " " + title + " "
            lw = self.display_width(label)
            if lw < inner_w:
                top = "┌─" + label + "─" * (inner_w - lw - 1) + "┐"
        mid = "│" + " " * inner_w + "│"
        bot = "└" + "─" * inner_w + "┘"
        self.put(row, col, top, clear_line=False)
        for j in range(1, height - 1):
            self.put(row + j, col, mid, clear_line=False)
        self.put(row + height - 1, col, bot, clear_line=False)

    # ---------- 光标（进缓冲） ----------
    def move_to(self, row, col):
        """把光标移到 (row, col)，1-based。"""
        if not self.is_tty:
            return
        self._buf.append(_cursor_to_seq(row, col))

    def save_cursor(self):
        """保存当前光标位置。"""
        if self.is_tty:
            self._buf.append(_save_cursor_seq())

    def restore_cursor(self):
        """恢复上次保存的光标位置。"""
        if self.is_tty:
            self._buf.append(_restore_cursor_seq())

    # ---------- 清屏（进缓冲） ----------
    def clear(self):
        """清整屏并归位光标。"""
        if self.is_tty:
            self._buf.append(_clear_screen_seq())

    def clear_row(self, row):
        """清除指定行（1-based）。"""
        if not self.is_tty:
            return
        self._buf.append(_cursor_to_seq(row, 1))
        self._buf.append(_clear_line_seq())

    def clear_rows(self, start, end):
        """清除连续多行 [start, end]，1-based，闭区间。"""
        for r in range(start, end + 1):
            self.clear_row(r)

    # ---------- 输出 ----------
    def write_raw(self, text):
        """立即输出原始文本（不走缓冲），用于 OSC / 临时调试等场景。"""
        if not self.is_tty:
            return
        self._write(text)

    def set_title(self, title):
        """设置终端窗口标题（OSC 0），立即输出，不走缓冲。

        标题可含任意字符（包括 ``{`` / ``}`` / ``:``），不会被误解析。
        """
        if not self.is_tty:
            return
        self._write(_set_title_seq(title))

    def render(self):
        """把缓冲区内容一次性刷到终端。"""
        if not self.is_tty or not self._buf:
            self._buf.clear()
            return
        self._write("".join(self._buf))
        self._buf.clear()

    # ---------- 私有 ----------
    def _write(self, s):
        self.stream.write(s)
        self.stream.flush()

