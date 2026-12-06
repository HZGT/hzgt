"""命令行行式输出层。

画布（:class:`~hzgt.core.terminal`）适合固定画面；日志和一次性文本输出需要
按行写入，才能在管道、IDE、CI 中正常显示。本模块在画布之上提供一层轻量的
``Console``：TTY 下带颜色和框线，非 TTY 下自动退化为纯文本。
"""

from __future__ import annotations

import os
import re
import shutil
import sys
import unicodedata
from typing import Iterable, Sequence

from ..core import TerminalCanvas
from .formatting import _render_grid_table
from .theme import apply_style

_RESET = "\x1b[0m"

# CSI / OSC / 单字符转义序列，用于宽度计算和纯文本降级时剥离颜色。
_ANSI_RE = re.compile(r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07]*(?:\x07|\x1b\\)|[@-_])")


def strip_ansi(text: str) -> str:
    """移除 ANSI 控制序列，供非 TTY 输出使用。"""
    return _ANSI_RE.sub("", text)


def _char_width(ch: str) -> int:
    if unicodedata.combining(ch):
        return 0
    return 2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1


def _truncate(text: str, width: int) -> str:
    """按显示宽度截断字符串，保留 ANSI 序列，超出部分用省略号。"""
    if width <= 0:
        return ""
    if TerminalCanvas.display_width(text) <= width:
        return text

    out: list[str] = []
    used = 0
    i = 0
    while i < len(text):
        match = _ANSI_RE.match(text, i)
        if match:
            out.append(match.group(0))
            i = match.end()
            continue
        ch = text[i]
        cw = _char_width(ch)
        if used + cw > width - 1:
            out.append("…")
            break
        out.append(ch)
        used += cw
        i += 1
    return "".join(out) + _RESET


def _wrap(text: str, width: int) -> list[str]:
    """按显示宽度逐字符换行，适合中英文混排。"""
    if width <= 0:
        return [""]
    text = strip_ansi(text)
    if not text:
        return [""]

    lines: list[str] = []
    buf: list[str] = []
    used = 0
    for ch in text:
        cw = _char_width(ch)
        if used + cw > width and buf:
            lines.append("".join(buf))
            buf = [ch]
            used = cw
        else:
            buf.append(ch)
            used += cw
    if buf:
        lines.append("".join(buf))
    return lines


class Console:
    """按行输出的命令行控制台。"""

    def __init__(self, stream=None, err_stream=None):
        self.out = stream if stream is not None else sys.stdout
        self.err = err_stream if err_stream is not None else sys.stderr
        self.is_tty = self._isatty(self.out)
        self.color = (
            self.is_tty
            and not os.environ.get("NO_COLOR")
            and os.environ.get("TERM") != "dumb"
        )
        try:
            self.width = shutil.get_terminal_size((80, 24)).columns if self.is_tty else 100
        except Exception:
            self.width = 100

    @staticmethod
    def _isatty(stream) -> bool:
        try:
            return bool(stream.isatty())
        except Exception:
            return False

    def paint(self, text: str, *codes: str) -> str:
        """仅在支持颜色时包裹 ANSI 序列。"""
        if not self.color or not codes:
            return text
        return "".join(codes) + text + _RESET

    def style(self, text: str, key: str, section: str = "common") -> str:
        """按 ``theme.ini`` 中的配色给文本着色。"""
        if not self.color:
            return str(text)
        return apply_style(text, key, section)

    def write(self, text: str = "", *, err: bool = False) -> None:
        """写入一段文本并保证以换行结尾。"""
        stream = self.err if err else self.out
        if not self.color:
            text = strip_ansi(text)
        stream.write(text)
        if not text.endswith("\n"):
            stream.write("\n")
        stream.flush()

    def panel(
            self,
            title: str,
            lines: Iterable[str],
            *,
            err: bool = False,
            raw: bool = False,
    ) -> None:
        """输出带边框的面板；``raw=True`` 时不自动换行。"""
        if isinstance(lines, str):
            lines = lines.splitlines()

        width = max(24, min(self.width - 2, 100))
        inner = width - 4
        body: list[str] = []
        for line in lines:
            line = str(line).rstrip("\n")
            body.extend([_truncate(line, inner)] if raw else _wrap(line, inner))
        if not body:
            body = [""]

        if self.color:
            tl, tr, bl, br, horiz, vert = "┌", "┐", "└", "┘", "─", "│"
        else:
            tl = tr = bl = br = "+"
            horiz, vert = "-", "|"
        edge = lambda s: self.style(s, "frame")

        title_text = f" {title} " if title else ""
        if TerminalCanvas.display_width(title_text) > width - 2:
            title_text = _truncate(title_text, width - 2)
        title_width = TerminalCanvas.display_width(title_text)
        title_part = self.style(title_text, "title") if title_text else ""
        self.write(edge(tl) + title_part + edge(horiz * (width - 2 - title_width)) + edge(tr), err=err)

        for line in body:
            pad = inner - TerminalCanvas.display_width(line)
            if pad < 0:
                line = _truncate(line, inner)
                pad = 0
            self.write(edge(vert) + " " + line + " " * pad + " " + edge(vert), err=err)

        self.write(edge(bl) + edge(horiz * (width - 2)) + edge(br), err=err)

    def table(self, headers: Sequence[str], rows: Sequence[Sequence[str]], title: str = "",
              *, section: str = "common", column_styles: Sequence[str] | None = None) -> None:
        """输出网格表格。

        :param section: 配色分段（``common`` / ``ips`` / ``logs`` ...）
        :param column_styles: 每列的配色键，例如 ``["index", "iface"]``
        """
        if title:
            self.write(self.style(title, "title", section))

        def _cell(index: int, text: str) -> str:
            if column_styles and index < len(column_styles) and column_styles[index]:
                return self.style(text, column_styles[index], section)
            return text

        self.write(_render_grid_table(
            headers, rows,
            border=lambda text: self.style(text, "frame"),
            header=lambda text: self.style(text, "header"),
            cell=_cell,
        ))

    def help(self, text: str, command_path: str = "") -> None:
        """渲染 click 生成的帮助文本。"""
        lines = [self._style_help_line(line) for line in text.splitlines()]
        title = f"{command_path} · 帮助" if command_path else "帮助"
        self.panel(title, lines, raw=True)

    def _style_help_line(self, line: str) -> str:
        stripped = line.strip()
        if stripped.startswith("Usage:"):
            return self.style(line, "title")
        if stripped in ("Options:", "Commands:", "Arguments:"):
            return self.style(line, "header")

        match = re.match(r"^(\s{2,})(-{1,2}[\w-]+(?:,\s*-{1,2}[\w-]+)*)(.*)$", line)
        if match:
            return match.group(1) + self.style(match.group(2), "help_key") + match.group(3)

        match = re.match(r"^(\s{2,})([A-Za-z_][\w-]*)(\s{2,}.*)$", line)
        if match:
            return match.group(1) + self.style(match.group(2), "help_command") + match.group(3)
        return line

    def info(self, message: str) -> None:
        self.write(f"{self.style('[+]', 'ok')} {message}")

    def success(self, message: str) -> None:
        self.write(f"{self.style('[ok]', 'ok')} {message}")

    def warn(self, message: str) -> None:
        self.write(f"{self.style('[!]', 'warn')} {message}")

    def error(self, message: str) -> None:
        self.write(f"{self.style('[-]', 'error')} {message}", err=True)


console = Console()
