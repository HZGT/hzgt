"""长驻命令的画布日志面板。

``fs`` / ``ftps`` / ``docs`` / ``install`` 这类命令会持续产生日志。这里用
:class:`~hzgt.core.TerminalCanvas` 在 TTY 上维护一个固定画面，只保留最近几条日志；
非 TTY 时自动退化为逐行输出，避免破坏管道和日志重定向。

画面采用「先构造完整帧、再按行 diff」的方式刷新：只有内容变化的行才会重写，
不再每帧清屏，从而消除闪烁；终端尺寸变化时才整屏重绘。
"""

from __future__ import annotations

import logging
import threading
from collections import deque
from typing import Callable, Iterable

from ..core import TerminalCanvas
from ..core.log import set_log
from .config import LOG_DIR, load_config
from .console import Console, strip_ansi

_RESET = "\x1b[0m"
_BOLD = "\x1b[1m"
_RED = "\x1b[31m"
_YELLOW = "\x1b[33m"
_CYAN = "\x1b[36m"


def _truncate(text: str, width: int) -> str:
    from .console import _truncate as truncate

    return truncate(text, width)


class _LiveLogHandler(logging.Handler):
    """把日志记录追加到 ``LiveDashboard`` 的滚动缓冲区。"""

    def __init__(self, dashboard: "LiveDashboard"):
        super().__init__()
        self.dashboard = dashboard
        self.setFormatter(logging.Formatter(
            "%(asctime)s %(levelname)-7s %(message)s",
            datefmt="%H:%M:%S",
        ))

    def emit(self, record: logging.LogRecord) -> None:
        try:
            text = self.format(record)
        except Exception:
            self.handleError(record)
            return
        for line in text.splitlines() or [""]:
            self.dashboard.push_log(line, record.levelno)


def _default_max_logs() -> int:
    try:
        value = int(load_config()["cli"]["max_logs"])
    except Exception:
        value = 8
    return max(1, min(value, 50))


class LiveDashboard:
    """保留最近若干条日志的终端画布。

    TTY 下按行刷新画面；非 TTY 下只输出标题、状态、网址和日志行，不做光标控制。
    """

    def __init__(self, title: str, *, max_logs: int | None = None):
        self.title = title
        self.max_logs = _default_max_logs() if max_logs is None else max(1, int(max_logs))
        self._console = Console()
        self._logs: deque[tuple[int, str]] = deque(maxlen=self.max_logs)
        self._status: list[str] = []
        self._urls: list[str] = []
        self._notes_title: str = ""
        self._notes: list[str] = []
        self._stats_provider: Callable[[], Iterable[str]] | None = None
        self._lock = threading.Lock()
        self._render_lock = threading.Lock()
        self._canvas: TerminalCanvas | None = None
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._handler = _LiveLogHandler(self)
        self._loggers: list[str] = []
        self._last_lines: list[str] = []
        self._last_size: tuple[int, int] | None = None

    # ---------- 生命周期 ----------
    def __enter__(self) -> "LiveDashboard":
        if not self._console.is_tty:
            self._console.write(self._paint(self.title, _BOLD, _CYAN))
            with self._lock:
                status = list(self._status)
                urls = list(self._urls)
            for line in status:
                self._console.write(f"  {line}")
            for url in urls:
                self._console.write(f"  {url}")
            return self

        self._canvas = TerminalCanvas(alt_screen=True, hide_cursor=True)
        self._canvas.__enter__()
        self._canvas.set_title(self.title)
        self._draw()
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._loop, name="hzgt-live", daemon=True
        )
        self._thread.start()
        return self

    def __exit__(self, *exc_info) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=1.0)
            self._thread = None
        if self._canvas is not None:
            self._canvas.__exit__(None, None, None)
            self._canvas = None

        # 关闭本次命令创建的日志 handler，释放文件句柄，
        # 这样在子环境里刚退出 fs/docs/ftps 也能顺利执行 clean。
        for name in self._loggers:
            logger = logging.getLogger(name)
            for handler in list(logger.handlers):
                logger.removeHandler(handler)
                try:
                    handler.close()
                except Exception:
                    pass
            if hasattr(logger, "_hzgt_log_config"):
                delattr(logger, "_hzgt_log_config")
        self._loggers.clear()

    # ---------- 外部接口 ----------
    def logger(self, name: str) -> logging.Logger:
        """创建只写画布（以及用户日志目录）的 logger，不向控制台重复输出。"""
        short = name.rsplit('.', 1)[-1]
        self._loggers.append(name)
        return set_log(
            name,
            fpath=str(LOG_DIR / short),
            fname=f"{short}.log",
            level="INFO",
            console_enabled=False,
            custom_handlers=[self._handler],
            async_logging=False,
            force_reconfigure=True,
        )

    def push_log(self, line: str, level: int = logging.INFO) -> None:
        """追加一条日志；非 TTY 下直接写到控制台。"""
        with self._lock:
            self._logs.append((level, strip_ansi(line)))
        if self._canvas is None:
            self._console.write(line)

    def set_status(self, lines: Iterable[str]) -> None:
        """设置状态区。"""
        with self._lock:
            self._status = [str(line) for line in lines]
        if self._canvas is None:
            for line in self._status:
                self._console.write(f"  {line}")
        else:
            self._draw()

    def set_urls(self, urls: Iterable[str]) -> None:
        """设置固定展示的可用网址。"""
        with self._lock:
            self._urls = [str(url) for url in urls]
        if self._canvas is None:
            for url in self._urls:
                self._console.write(f"  {url}")
        else:
            self._draw()

    def set_notes(self, title: str, lines: Iterable[str]) -> None:
        """设置一段固定说明（如 FTP 常用命令），显示在网址与统计之间。"""
        with self._lock:
            self._notes_title = str(title)
            self._notes = [str(line) for line in lines]
        if self._canvas is None:
            if self._notes_title:
                self._console.write(f"  {self._notes_title}")
            for line in self._notes:
                self._console.write(f"  {line}")
        else:
            self._draw()

    def set_stats_provider(self, provider: Callable[[], Iterable[str]]) -> None:
        """设置统计区回调；每次重绘都会调用它取最新数据。"""
        with self._lock:
            self._stats_provider = provider
        if self._canvas is not None:
            self._draw()

    # ---------- 渲染 ----------
    def _paint(self, text: str, *codes: str) -> str:
        if not self._console.color or not codes:
            return text
        return "".join(codes) + text + _RESET

    def _style(self, text: str, key: str, section: str = "common") -> str:
        return self._console.style(text, key, section)

    @staticmethod
    def _level_color(level: int) -> str:
        if level >= logging.ERROR:
            return _RED
        if level >= logging.WARNING:
            return _YELLOW
        return ""

    def _build_lines(self, rows: int, cols: int) -> list[str]:
        with self._lock:
            status = list(self._status)
            urls = list(self._urls)
            notes_title = self._notes_title
            notes = list(self._notes)
            logs = list(self._logs)
            provider = self._stats_provider

        stats: list[str] = []
        if provider is not None:
            try:
                stats = [str(line) for line in provider()]
            except Exception:
                stats = []

        rule = self._style("─" * cols, "frame")
        header: list[str] = [
            self._style(_truncate(self.title, cols), "title"),
            rule,
        ]
        # 头部预算：给日志标题、至少 3 行日志和页脚留空间
        budget = max(4, rows - 5)
        used = 2

        def add_section(block: list[str], title_line: str | None = None) -> None:
            """按预算加入一个区块；放不下时保留部分并给出省略提示。"""
            nonlocal used
            if not block and not title_line:
                return
            rows_left = budget - used
            if rows_left <= 0:
                return

            lines_to_add = ([title_line] if title_line else []) + block
            if len(lines_to_add) + 1 > rows_left:
                keep = rows_left - 2  # 留出省略行和分隔线
                if keep > 0:
                    omitted = len(lines_to_add) - keep
                    lines_to_add = lines_to_add[:keep] + [
                        self._style(f"…（已省略 {omitted} 行）", "muted")
                    ]
                else:
                    # 只剩一行空间时，优先显示标题/第一行
                    lines_to_add = lines_to_add[:max(0, rows_left - 1)]

            if not lines_to_add:
                return
            header.extend(lines_to_add)
            header.append(rule)
            used += len(lines_to_add) + 1

        # 用户列表可能很长，先截断，避免挤掉网址和常用命令
        status_lines = [self._style(_truncate(line, cols), "value") for line in status]
        if len(status_lines) > 5:
            status_lines = status_lines[:4] + [
                self._style(f"…（还有 {len(status) - 4} 行）", "muted")
            ]
        add_section(status_lines)
        add_section(
            ["  " + self._style(_truncate(url, max(1, cols - 2)), "url", "server") for url in urls],
            title_line=self._style("可用网址", "header") if urls else None,
        )
        add_section(
            ["  " + _truncate(line, max(1, cols - 2)) for line in notes],
            title_line=self._style(notes_title, "header") if notes and notes_title else None,
        )
        add_section([self._style(_truncate(line, cols), "stat", "server") for line in stats])

        lines = list(header)
        lines.append(self._style("运行日志", "header"))
        log_rows = rows - len(lines) - 1
        if log_rows <= 0:
            lines = lines[:max(1, rows - 1)]
        else:
            visible = logs[-min(len(logs), log_rows):]
            for level, line in visible:
                color = self._level_color(level)
                text = _truncate(line, cols)
                lines.append(self._paint(text, color) if color else text)
            while len(lines) < rows - 1:
                lines.append("")

        if len(lines) < rows:
            lines.append(self._style(_truncate("Ctrl+C 退出", cols), "muted"))
        return lines[:rows]

    def _draw(self) -> None:
        canvas = self._canvas
        if canvas is None:
            return
        with self._render_lock:
            rows, cols = canvas.size()
            if rows < 5 or cols < 20:
                return

            if self._last_size != (rows, cols):
                canvas.clear()
                self._last_size = (rows, cols)
                self._last_lines = []

            lines = self._build_lines(rows, cols)
            if len(lines) < rows:
                lines.extend([""] * (rows - len(lines)))

            for index, line in enumerate(lines, 1):
                previous = self._last_lines[index - 1] if index <= len(self._last_lines) else None
                if line != previous:
                    canvas.put_row(index, line)
            self._last_lines = lines
            canvas.render()

    def _loop(self) -> None:
        while not self._stop.wait(0.2):
            try:
                self._draw()
            except Exception:
                # 渲染线程不能因为一次异常退出，下个周期继续重试。
                pass
