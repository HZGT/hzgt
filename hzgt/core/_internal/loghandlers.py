# -*- coding: utf-8 -*-
"""日志 handler / formatter / filter 实现（core 内部实现）。

由 :func:`hzgt.core.log.set_log` 组合使用，不属于对外公开 API。
"""

import atexit
import json
import logging
import os
import queue
import re
import sys
import threading
import time
import warnings
import weakref
from pathlib import Path

from ..strop import restrop


# LogRecord 标准属性（含 3.12 的 taskName 与 exc_text）
_STANDARD_ATTRS = {
    'args', 'asctime', 'created', 'exc_info', 'exc_text', 'filename',
    'funcName', 'levelname', 'levelno', 'lineno', 'message', 'module',
    'msecs', 'msg', 'name', 'pathname', 'process', 'processName',
    'relativeCreated', 'stack_info', 'thread', 'threadName', 'taskName',
}

# 格式字符串里由本模块或 logging 提供、无需用户声明的字段
_ALLOWED_BUILTIN_FIELDS = _STANDARD_ATTRS | {'message', 'asctime', 'relpath'}

# JSON 输出固定使用的键，动态字段不能与之重名
_JSON_RESERVED_KEYS = {
    "timestamp", "level", "logger", "message", "file", "line",
    "function", "process", "thread", "thread_name", "exception",
}

# 动态字段禁止使用的名字：标准属性、库内部字段、JSON 保留键
_RESERVED_CONTEXT_NAMES = _STANDARD_ATTRS | _JSON_RESERVED_KEYS | {"relpath"}

_FIELD_PATTERN = re.compile(r"%\((\w+)\)")

# 包根目录：用于把告警定位到用户代码，而不是库内部
_PKG_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _warn_external(message: str) -> None:
    """发出归属到调用方代码的警告。

    ``set_log`` 外层有 ``vargs`` 包装，库内部也可能再转一层，固定的
    ``stacklevel`` 无法同时覆盖。这里向上找到第一个不在 hzgt 包内的栈帧，
    用它离 ``warnings.warn`` 的深度作为 ``stacklevel``。
    """
    depth = 1
    frame = sys._getframe(1)
    prefix = _PKG_DIR + os.sep
    while frame is not None and os.path.abspath(frame.f_code.co_filename).startswith(prefix):
        depth += 1
        frame = frame.f_back
    # depth 指向最后一个包内帧，+1 才是包外的用户帧
    warnings.warn(message, UserWarning, stacklevel=depth + 1)


class _AsyncHandlerRegistry:
    """异步 handler 注册表：弱引用记录所有异步 handler，进程退出时统一停止队列。"""

    _instance = None
    _lock = threading.Lock()

    def __new__(cls):
        if cls._instance is None:
            with cls._lock:
                if cls._instance is None:
                    instance = super().__new__(cls)
                    instance._handlers = weakref.WeakSet()
                    instance._closed = False
                    atexit.register(instance.close_all)
                    # 属性初始化完成后再发布，避免其他线程拿到半初始化实例
                    cls._instance = instance
        return cls._instance

    def register(self, handler):
        with self._lock:
            if not self._closed:
                self._handlers.add(handler)

    def close_all(self):
        with self._lock:
            if self._closed:
                return
            self._closed = True
            handlers = list(self._handlers)
            self._handlers.clear()
        for handler in handlers:
            try:
                handler.stop()
            except Exception:
                pass


def _extract_format_fields(*formats):
    """
    从若干 logging 格式字符串中提取 ``%(字段名)s`` 形式引用的字段。

    :param formats: 任意数量的格式字符串，``None`` 或空串会被跳过
    :return: 字段名集合
    """
    fields = set()
    for fmt in formats:
        if fmt:
            fields.update(_FIELD_PATTERN.findall(fmt))
    return fields


def _validate_format_fields(*formats, declared=frozenset()) -> None:
    """启动时校验格式字符串里的字段是否都已声明。

    合法字段 = logging 标准属性 + 本模块内置字段 + ``declared``（动态字段）。
    有任何未知字段直接抛 ``ValueError``，避免运行到第一条日志时才 ``KeyError``。
    """
    declared = set(declared)
    errors = []
    for i, fmt in enumerate(formats):
        if not fmt:
            continue
        unknown = _extract_format_fields(fmt) - _ALLOWED_BUILTIN_FIELDS - declared
        if unknown:
            errors.append(f"  格式 #{i + 1} 引用了未声明的字段: {sorted(unknown)}")
    if errors:
        raise ValueError(
            "日志格式引用了未声明的字段，请通过 set_log(context_vars=...) "
            "或 context_providers=... 声明，或改用 logging 标准属性。\n"
            + "\n".join(errors)
            + f"\n  已声明字段: {sorted(declared)}"
            + f"\n  可用标准字段: {sorted(_ALLOWED_BUILTIN_FIELDS)}"
        )


class _JSONFormatter(logging.Formatter):
    """极简扁平 JSON formatter。

    输出固定基础字段，并附带 ``extra_fields`` 中声明的动态字段；需要筛选
    字段、改名或嵌套结构时，请使用 ``custom_handlers`` 自己挂 formatter。
    """

    def __init__(self, datefmt=None, extra_fields: tuple = ()):
        super().__init__(datefmt=datefmt)
        self.extra_fields = tuple(extra_fields)

    def format(self, record):
        payload = {
            "timestamp": self.formatTime(record, self.datefmt),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
            "file": record.filename,
            "line": record.lineno,
            "function": record.funcName,
            "process": record.process,
            "thread": record.thread,
            "thread_name": record.threadName,
            "exception": '',
        }
        for field in self.extra_fields:
            payload[field] = getattr(record, field, "")
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)

        return json.dumps(payload, ensure_ascii=False, default=str)


class _PathFilter(logging.Filter):
    """为 LogRecord 添加 relpath 属性，仅在 ``path_display="relpath"`` 时安装。

    用 ``os.path.relpath`` 代替 ``Path.resolve()``，避免每条日志都触发 stat；
    相对路径结果按 pathname 缓存，模块数量有限，不会无限增长。
    """

    def __init__(self, project_root=None):
        super().__init__()
        self.project_root = str(Path(project_root).resolve() if project_root else Path.cwd())
        self._cache = {}

    def filter(self, record):
        abs_path = record.pathname
        rel_path = self._cache.get(abs_path)
        if rel_path is None:
            try:
                rel = os.path.relpath(abs_path, self.project_root)
                rel_path = abs_path if rel.startswith("..") else rel.replace(os.sep, "/")
            except ValueError:
                rel_path = abs_path
            self._cache[abs_path] = rel_path
        record.relpath = rel_path
        return True


class _ContextFilter(logging.Filter):
    """把 ``context_vars`` / ``context_providers`` 的值注入 LogRecord。

    同名冲突与保留字段在 ``set_log`` 阶段已拒绝；未取到值时使用
    ``context_defaults``，再退回空串。provider 抛出的异常会被吞掉并退回
    默认值，避免上下文字段的问题影响日志本身。
    """

    def __init__(self, context_vars=None, context_providers=None,
                 context_defaults=None):
        super().__init__()
        self._vars = dict(context_vars or {})
        self._providers = dict(context_providers or {})
        self._defaults = dict(context_defaults or {})

    def filter(self, record):
        for field_name, var in self._vars.items():
            try:
                value = var.get(None)
            except Exception:
                value = None
            if value is None:
                value = self._defaults.get(field_name, "")
            setattr(record, field_name, value)

        for field_name, provider in self._providers.items():
            try:
                value = provider()
            except Exception:
                value = None
            if value is None:
                value = self._defaults.get(field_name, "")
            setattr(record, field_name, value)

        return True


def _get_path_format_attr(path_display: str) -> str:
    """
    把日志路径显示方式映射为 ``LogRecord`` 上对应的属性名。

    :param path_display: ``filename`` / ``relpath`` / ``abspath`` / ``module``
    :return: 可写入格式字符串的字段名，未知值回退 ``filename``
    """
    return {
        'filename': 'filename',
        'relpath': 'relpath',
        'abspath': 'pathname',
        'module': 'module',
    }.get(path_display, 'filename')


def _detect_project_root() -> str:
    """从当前工作目录向上查找项目标记，找不到就返回当前目录。

    只用强标记（.git / pyproject.toml / setup.py）；像 .env 这类文件在子目录
    里也很常见，用它判断会把根目录误判到子目录。
    """
    markers = (".git", "pyproject.toml", "setup.py")
    current = Path.cwd().resolve()
    for candidate in (current, *current.parents):
        if any((candidate / marker).exists() for marker in markers):
            return str(candidate)
    return str(current)


def _console_color_enabled(console_color: bool) -> bool:
    """控制台颜色需要同时满足：显式开启、未设置 NO_COLOR、stderr 是终端。"""
    if not console_color:
        return False
    if os.environ.get("NO_COLOR"):
        return False
    try:
        return bool(sys.stderr.isatty())
    except Exception:
        return False


def _build_format(style: str, path_attr: str, color: bool = False) -> str:
    """生成控制台/文件共用的默认格式。

    彩色只用于控制台；文件始终走非彩色分支，避免 ANSI 转义码污染日志文件。
    """
    if style == "loguru":
        if color:
            return (
                restrop("%(asctime)s", f=2) + " | " +
                restrop("%(levelname)-8s", f=3) + " | " +
                restrop(f"%({path_attr})s", f=6) + ":" +
                restrop("%(funcName)s", f=6) + ":" +
                restrop("%(lineno)d", f=6) + " | " +
                restrop("%(message)s", m=1, f=9)
            )
        return (
            f"%(asctime)s | %(levelname)-8s | "
            f"%({path_attr})s:%(funcName)s:%(lineno)d | %(message)s"
        )

    if color:
        return (
            restrop("[%(asctime)s] ", f=6) +
            restrop("[%(threadName)s] ", f=5) +
            restrop(f"[%({path_attr})s:%(lineno)-4d] ", f=4) +
            restrop("[%(levelname)-7s] ", f=3) +
            "%(message)s"
        )
    return (
        f"[%(asctime)s] [%(threadName)s] [%({path_attr})s:%(lineno)-4d] "
        f"[%(levelname)-7s] %(message)s"
    )


class _AsyncLogHandler(logging.Handler):
    """把普通日志的落盘动作挪到后台线程，ERROR 及以上保持同步写。

    ERROR/CRITICAL 同步写是为了让进程崩溃前的最后一条错误日志不留在队列里；
    代价是与前序日志可能存在极小的乱序，错误日志量小，可以接受。
    """

    def __init__(self, base_handler: logging.Handler, queue_size: int = 10000,
                 batch_size: int = 100, flush_interval: float = 1.0):
        super().__init__()
        self.base_handler = base_handler
        self.queue = queue.Queue(maxsize=queue_size)
        self.batch_size = batch_size
        self.flush_interval = flush_interval
        self._stop_event = threading.Event()
        self._stop_lock = threading.Lock()
        self._drop_lock = threading.Lock()
        self._dropped = 0
        self._closed = False
        # 继承被包装 handler 的级别，否则包装器的 NOTSET 会绕过级别过滤
        self.setLevel(base_handler.level)
        self._worker_thread = threading.Thread(
            target=self._process_logs, name="AsyncLogWorker", daemon=True
        )
        self._worker_thread.start()
        _AsyncHandlerRegistry().register(self)

    def emit(self, record):
        # 错误日志绕过队列直接写，进程退出过程中也尽量保留最后一条
        if record.levelno >= logging.ERROR and not self._closed:
            try:
                self.base_handler.handle(record)
            except Exception:
                self.base_handler.handleError(record)
            return

        if self._stop_event.is_set() or self._closed:
            return

        try:
            self.queue.put_nowait(record)
            return
        except queue.Full:
            pass

        # 队列满：丢弃最旧一条来腾位置，并记录丢弃次数
        with self._drop_lock:
            self._dropped += 1
            notify = self._dropped == 1 or self._dropped % 1000 == 0
            dropped = self._dropped
        try:
            self.queue.get_nowait()
            self.queue.task_done()
        except queue.Empty:
            pass
        try:
            self.queue.put_nowait(record)
        except queue.Full:
            pass

        # 只在首次和每 1000 次时提示，避免刷屏
        if notify:
            sys.stderr.write(
                f"[AsyncLogHandler] Queue full, dropped oldest log "
                f"(total dropped={dropped})\n"
            )

    def _process_logs(self):
        batch = []
        last_flush = time.time()
        try:
            while not self._stop_event.is_set() or not self.queue.empty():
                try:
                    record = self.queue.get(timeout=0.1)
                except queue.Empty:
                    now = time.time()
                    if batch and (now - last_flush) >= self.flush_interval:
                        self._process_batch(batch)
                        batch.clear()
                        last_flush = now
                    if self._stop_event.is_set() and self.queue.empty():
                        break
                    continue
                batch.append(record)
                now = time.time()
                if (len(batch) >= self.batch_size
                        or self.queue.empty()
                        or (now - last_flush) >= self.flush_interval):
                    self._process_batch(batch)
                    batch.clear()
                    last_flush = now
                self.queue.task_done()
        finally:
            if batch:
                self._process_batch(batch)
            # 异常退出时把剩余队列 drain，保证 queue.join() 能返回
            while True:
                try:
                    self.queue.get_nowait()
                    self.queue.task_done()
                except queue.Empty:
                    break

    def _process_batch(self, batch):
        for record in batch:
            try:
                self.base_handler.handle(record)
            except Exception:
                self.base_handler.handleError(record)

    def _drain_sync(self):
        """后台线程超时未退出时，由调用线程把剩余记录直接写完。"""
        while True:
            try:
                record = self.queue.get_nowait()
            except queue.Empty:
                return
            try:
                self.base_handler.handle(record)
            except Exception:
                self.base_handler.handleError(record)
            finally:
                self.queue.task_done()

    def stop(self):
        with self._stop_lock:
            if self._closed:
                return
            self._stop_event.set()
            # 先给后台线程时间把队列自然排空；超时则同步兜底，避免永久阻塞
            self._worker_thread.join(timeout=5)
            if self._worker_thread.is_alive():
                self._drain_sync()
            self.base_handler.close()
            self._closed = True

    def close(self):
        self.stop()
        super().close()
