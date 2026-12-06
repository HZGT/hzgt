# -*- coding: utf-8 -*-
"""ANSI 终端画布：在屏幕任意位置刷新文本，实现面板 / TUI 效果。

``TerminalCanvas`` 提供光标定位、清屏清行、光标显隐、备用屏幕、窗口标题、
显示宽度计算与环境诊断；颜色和样式复用 :func:`hzgt.core.strop.restrop`。

Demo 需在系统终端中运行::

    hzgt demos terminal              # 跑 demo
    hzgt demos terminal --diagnose   # 只看环境诊断

按 Ctrl+C 退出。
"""

import os
import shutil
import sys

import unicodedata

from ._internal.ansi import (
    _ansi_len,
    _get_console_handle,
    _enable_ansi,
    _rebind_console,
    _esc_char,
    _reset_seq,
    _cursor_to_seq,
    _clear_screen_seq,
    _clear_line_seq,
    _clear_to_eol_seq,
    _hide_cursor_seq,
    _show_cursor_seq,
    _alt_screen_on_seq,
    _alt_screen_off_seq,
    _save_cursor_seq,
    _restore_cursor_seq,
    _set_title_seq,
)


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
            self.init_environment()

        self.stream = stream if stream is not None else sys.stdout
        try:
            self._is_tty = bool(self.stream.isatty())
        except Exception as exc:
            self._is_tty = False

        self.hide_cursor = hide_cursor
        self.alt_screen = alt_screen
        self._buf = []  # 双缓冲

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
