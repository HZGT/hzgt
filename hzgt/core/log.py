"""统一日志配置。

``set_log`` 支持控制台/文件/JSON 三种输出、按大小轮转、路径显示策略、
自定义 handler、动态上下文字段与可选的异步队列。它只负责用最少的参数快速
拿到一个可用的 logger，不做采样、聚合之类的框架级功能。

动态字段通过 ``context_vars`` / ``context_providers`` 声明，格式里用
``%(字段名)s`` 引用，由库在运行时自动注入 LogRecord。

格式字符串里引用不存在的字段会在 ``set_log`` 调用时直接抛 ``ValueError``，
避免运行时 ``KeyError``。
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
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any, Callable, List, Literal, Mapping, Optional, Union

from .CONST import LOG_LEVEL as LOG_LEVEL_CONST
from .Decorator import vargs
from .fileop import ensure_file, ensure_suffix
from .strop import restrop

# ======================
# 常量与映射表
# ======================
_LEVEL_ENUMS = (
    logging.NOTSET, logging.DEBUG, logging.INFO,
    logging.WARNING, logging.ERROR, logging.CRITICAL,
)
_LEVEL_ALIASES = {
    "notset": logging.NOTSET,
    "warn": logging.WARNING,
    "fatal": logging.CRITICAL,
    **LOG_LEVEL_CONST,
}
_LEVEL_NAMES = {
    logging.NOTSET: "NOTSET",
    logging.DEBUG: "DEBUG",
    logging.INFO: "INFO",
    logging.WARNING: "WARNING",
    logging.ERROR: "ERROR",
    logging.CRITICAL: "CRITICAL",
}

LOG_LEVEL_DICT = {
    **{i: level for i, level in enumerate(_LEVEL_ENUMS)},
    **{level: level for level in _LEVEL_ENUMS},
    **_LEVEL_ALIASES,
    **{name.upper(): level for name, level in _LEVEL_ALIASES.items()},
}

LEVEL_NAME_DICT = {
    **{i: _LEVEL_NAMES[_LEVEL_ENUMS[i]] for i in range(len(_LEVEL_ENUMS))},
    **{level: _LEVEL_NAMES[level] for level in _LEVEL_ENUMS},
    **{name: _LEVEL_NAMES[level] for name, level in _LEVEL_ALIASES.items()},
    **{name.upper(): _LEVEL_NAMES[level] for name, level in _LEVEL_ALIASES.items()},
}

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

# 配置期全局锁：避免多线程同时重建 handler 导致日志丢失或重复
_CONFIG_LOCK = threading.Lock()
# 记录在 logger 上的配置快照，用于重复调用时比较参数差异
_CONFIG_ATTR = "_hzgt_log_config"
# 包根目录：用于把告警定位到用户代码，而不是库内部
_PKG_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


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


# ======================
# 全局异步处理器管理器
# ======================
class _AsyncHandlerRegistry:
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


# ======================
# 格式校验
# ======================
def _extract_format_fields(*formats: Optional[str]) -> set:
    fields = set()
    for fmt in formats:
        if fmt:
            fields.update(_FIELD_PATTERN.findall(fmt))
    return fields


def _validate_format_fields(*formats: Optional[str], declared=frozenset()) -> None:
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


# ======================
# JSON 格式化器（极简）
# ======================
class _JSONFormatter(logging.Formatter):
    """极简扁平 JSON formatter。

    输出固定基础字段，并附带 ``extra_fields`` 中声明的动态字段；需要筛选
    字段、改名或嵌套结构时，请使用 ``custom_handlers`` 自己挂 formatter。
    """

    def __init__(self, datefmt: Optional[str] = None,
                 extra_fields: tuple = ()):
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


# ======================
# 轻量级路径过滤器
# ======================
class _PathFilter(logging.Filter):
    """为 LogRecord 添加 relpath 属性，仅在 ``path_display="relpath"`` 时安装。

    用 ``os.path.relpath`` 代替 ``Path.resolve()``，避免每条日志都触发 stat；
    相对路径结果按 pathname 缓存，模块数量有限，不会无限增长。
    """

    def __init__(self, project_root: Optional[str] = None):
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


# ======================
# 辅助函数
# ======================
def _get_path_format_attr(path_display: str) -> str:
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


# ======================
# 异步日志处理器
# ======================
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


# ======================
# Handler 配置函数
# ======================
def _setup_console_handler(logger, console_enabled, console_format, datefmt,
                           style, path_display, console_color=False):
    if not console_enabled:
        return

    fmt = console_format or _build_format(
        style, _get_path_format_attr(path_display),
        color=_console_color_enabled(console_color)
    )
    handler = logging.StreamHandler()
    handler.setFormatter(logging.Formatter(fmt, datefmt=datefmt))
    logger.addHandler(handler)


def _setup_file_handler(logger, file_enabled, fpath, name, fname,
                        file_format, datefmt, maxBytes, backupCount, encoding,
                        style, async_logging, async_queue_size, async_batch_size,
                        async_flush_interval, path_display: str = 'filename'):
    if not file_enabled or not fpath:
        return
    log_name = ensure_suffix(name, fname=fname, suffix=".log")
    logfile = os.path.join(fpath, log_name)
    fmt = file_format or _build_format(style, _get_path_format_attr(path_display))

    try:
        ensure_file(logfile)
        file_handler = RotatingFileHandler(
            filename=logfile, encoding=encoding,
            maxBytes=maxBytes, backupCount=backupCount
        )
        file_handler.setFormatter(logging.Formatter(fmt, datefmt=datefmt))
        if async_logging:
            file_handler = _AsyncLogHandler(
                file_handler,
                queue_size=async_queue_size,
                batch_size=async_batch_size,
                flush_interval=async_flush_interval,
            )
        logger.addHandler(file_handler)
    except Exception as e:
        _warn_external(f"[set_log] 文件日志初始化失败，已跳过: {e}")


def _setup_json_handler(logger, json_enabled, fpath, name, fname,
                        datefmt, maxBytes, backupCount, encoding,
                        async_logging, async_queue_size, async_batch_size,
                        async_flush_interval, extra_fields=()):
    if not json_enabled or not fpath:
        return
    json_log_name = ensure_suffix(name, fname=fname, suffix=".json.log")
    json_logfile = os.path.join(fpath, json_log_name)

    try:
        ensure_file(json_logfile)
        json_handler = RotatingFileHandler(
            filename=json_logfile, encoding=encoding,
            maxBytes=maxBytes, backupCount=backupCount
        )
        json_handler.setFormatter(
            _JSONFormatter(datefmt=datefmt, extra_fields=extra_fields)
        )
        if async_logging:
            json_handler = _AsyncLogHandler(
                json_handler,
                queue_size=async_queue_size,
                batch_size=async_batch_size,
                flush_interval=async_flush_interval,
            )
        logger.addHandler(json_handler)
    except Exception as e:
        _warn_external(f"[set_log] JSON 日志初始化失败，已跳过: {e}")


def _add_custom_handlers(logger, custom_handlers, async_logging,
                         async_queue_size, async_batch_size, async_flush_interval):
    if not custom_handlers:
        return
    for handler in custom_handlers:
        if async_logging and isinstance(handler, logging.FileHandler):
            handler = _AsyncLogHandler(
                handler,
                queue_size=async_queue_size,
                batch_size=async_batch_size,
                flush_interval=async_flush_interval,
            )
        logger.addHandler(handler)


# ======================
# 公开接口
# ======================
@vargs({
    "level": set(LOG_LEVEL_DICT.keys()),
    "style": {"default", "loguru"},
    "path_display": {"filename", "relpath", "abspath", "module"},
})
def set_log(
        name: Optional[str] = None,
        fpath: Optional[str] = "logs",
        fname: Optional[str] = None,
        level: Union[int, str] = 2,

        console_enabled: bool = True,
        console_format: Optional[str] = None,
        console_color: bool = True,

        file_enabled: bool = True,
        file_format: Optional[str] = None,

        json_enabled: bool = False,

        datefmt: str = "%Y-%m-%d %H:%M:%S",
        maxBytes: int = 2 * 1024 * 1024,
        backupCount: int = 3,
        encoding: str = "utf-8",
        style: Literal["default", "loguru"] = "default",
        path_display: Literal['filename', 'relpath', 'abspath', 'module'] = 'filename',
        project_root: Optional[str] = None,

        custom_handlers: Optional[List[logging.Handler]] = None,

        context_vars: Optional[Mapping[str, Any]] = None,
        context_providers: Optional[Mapping[str, Callable[[], Any]]] = None,
        context_defaults: Optional[Mapping[str, Any]] = None,

        async_logging: bool = True,
        async_queue_size: int = 10000,
        async_batch_size: int = 100,
        async_flush_interval: float = 1.0,

        force_reconfigure: bool = False,
        propagate: bool = False
) -> logging.Logger:
    """
    创建或获取高级日志记录器，支持控制台、文件和 JSON 输出。

    重复调用同名 logger 时只会更新 ``level``：其余参数若与已生效配置不一致，
    会发出 ``UserWarning`` 并保持原配置，需要应用新配置请传
    ``force_reconfigure=True``。

    多进程部署时 ``RotatingFileHandler`` 的轮转不跨进程安全，请让每个进程
    使用不同的 ``fname``，或改用外部轮转（如 logrotate）。

    文件/JSON handler 创建失败时不会中断配置，只发出 ``UserWarning`` 并继续
    返回 logger，控制台输出不受影响。

    :param name: 日志器名称，None 表示配置根 logger
    :param fpath: 日志文件存放目录（默认 "logs"）；开启文件/JSON 输出时不能为空
    :param fname: 日志文件名，缺省时依次取 name、"root"
    :param level: 日志级别（默认 2/INFO）

    :param console_enabled: 是否启用控制台日志
    :param console_format: 控制台格式（None 使用默认结构化格式，自定义则原样使用）
    :param console_color: 控制台是否启用 ANSI 颜色；
        仅在未设置 NO_COLOR 且 stderr 是终端时才真正生效

    :param file_enabled: 是否启用文件日志
    :param file_format: 文件格式（None 或 "" 都使用默认格式）

    :param json_enabled: 是否输出 JSON 日志。
        默认输出扁平结构，只含基础字段；需要筛选字段、改名或嵌套结构时，
        请通过 ``custom_handlers`` 传入自定义 formatter，而不是依赖库参数。

    :param datefmt: 日期格式
    :param maxBytes: 单个文件最大字节数
    :param backupCount: 备份文件数量
    :param encoding: 文件编码
    :param style: 日志风格，"default" 或 "loguru"
    :param path_display: 路径显示方式
        - 'filename': 仅文件名
        - 'relpath': 相对 project_root 的路径
        - 'abspath': 绝对路径
        - 'module': 模块名（文件名去扩展名）
    :param project_root: 项目根目录，用于计算相对路径；
        为 None 时从当前目录向上查找 .git / pyproject.toml / setup.py

    :param custom_handlers: 自定义日志处理器列表。
        需要精细控制 JSON 结构、字段筛选、多目标输出时优先使用此参数，
        而不是给库增加配置参数。

    :param context_vars: 动态字段声明，键为格式中的字段名，值为
        ``contextvars.ContextVar``；运行时由库自动注入 LogRecord。
        格式里用 ``%(字段名)s`` 引用，例如
        ``context_vars={"request_id": request_id_ctx}`` 配合
        ``console_format="... [%(request_id)s] %(message)s"``。
    :param context_providers: 动态字段声明，值为无参可调用对象，每条日志
        调用一次；适合 ``socket.gethostname`` 这类轻量取值，避免数据库查询。
    :param context_defaults: 动态字段未取到值时的兜底值，缺省为空串。

    :param async_logging: 是否启用异步日志（ERROR 及以上仍同步写）
    :param async_queue_size: 异步队列大小（满时丢弃最旧记录）
    :param async_batch_size: 异步批量写入大小
    :param async_flush_interval: 异步批量刷盘间隔（秒），必须大于 0

    :param force_reconfigure: 强制重新配置现有日志器
    :param propagate: 是否向父 logger 传递

    :return: 配置好的日志记录器
    """
    if not fpath and (file_enabled or json_enabled):
        raise ValueError("file_enabled/json_enabled 为 True 时 fpath 不能为空")
    if async_flush_interval <= 0:
        raise ValueError("async_flush_interval 必须大于 0")

    # name 为空表示配置 root logger；fname 缺省时依次退回 name、"root"
    fname = fname or name or "root"
    fpath = os.fspath(fpath) if fpath else fpath

    # 动态字段：声明、命名与类型校验，确保格式校验能识别这些字段
    context_vars = dict(context_vars or {})
    context_providers = dict(context_providers or {})
    context_defaults = dict(context_defaults or {})
    duplicated = set(context_vars) & set(context_providers)
    if duplicated:
        raise ValueError(
            f"动态字段不能同时出现在 context_vars 与 context_providers 中: "
            f"{sorted(duplicated)}"
        )
    declared = set(context_vars) | set(context_providers)
    reserved = declared & _RESERVED_CONTEXT_NAMES
    if reserved:
        raise ValueError(f"动态字段名与日志标准属性冲突: {sorted(reserved)}")
    invalid_names = [n for n in declared if not str(n).isidentifier()]
    if invalid_names:
        raise ValueError(f"动态字段名必须是合法标识符: {invalid_names}")
    for field_name, var in context_vars.items():
        if not hasattr(var, "get"):
            raise ValueError(
                f"context_vars[{field_name!r}] 必须是 ContextVar（需要 get 方法）"
            )
    for field_name, provider in context_providers.items():
        if not callable(provider):
            raise ValueError(
                f"context_providers[{field_name!r}] 必须是可调用对象"
            )

    # 校验放在任何 handler 创建之前，避免配置失败后留下半成品
    _validate_format_fields(
        console_format if console_enabled else None,
        file_format if file_enabled else None,
        declared=declared,
    )

    # 只有真正会用到 relpath 时才解析/比较项目根，避免无关参数触发误报
    referenced = _extract_format_fields(
        console_format if console_enabled else None,
        file_format if file_enabled else None,
    )
    need_relpath = path_display == "relpath" or "relpath" in referenced
    if need_relpath:
        project_root = os.fspath(project_root) if project_root else _detect_project_root()

    custom_handlers = list(custom_handlers or [])
    config = {
        "console_enabled": console_enabled,
        "console_format": console_format,
        "console_color": console_color,
        "file_enabled": file_enabled,
        "file_format": file_format,
        "json_enabled": json_enabled,
        "fpath": fpath,
        "fname": fname,
        "datefmt": datefmt,
        "maxBytes": maxBytes,
        "backupCount": backupCount,
        "encoding": encoding,
        "style": style,
        "path_display": path_display,
        "project_root": project_root if need_relpath else None,
        "custom_handlers": custom_handlers,
        "context_vars": context_vars,
        "context_providers": context_providers,
        "context_defaults": context_defaults,
        "async_logging": async_logging,
        "async_queue_size": async_queue_size,
        "async_batch_size": async_batch_size,
        "async_flush_interval": async_flush_interval,
        "propagate": propagate,
    }

    logger = logging.getLogger(name)
    stale_handlers = []

    with _CONFIG_LOCK:
        saved = getattr(logger, _CONFIG_ATTR, None)
        display_name = logger.name or "root"

        if saved is not None and not force_reconfigure:
            changed = [k for k, v in config.items() if saved.get(k) != v]
            if changed:
                _warn_external(
                    f"logger {display_name!r} 已配置，以下参数与已生效配置不一致，"
                    f"本次被忽略: {', '.join(changed)}。"
                    "需要应用新配置请传 force_reconfigure=True。"
                )
            logger.setLevel(LOG_LEVEL_DICT[level])
            return logger

        if saved is None and logger.handlers and not force_reconfigure:
            _warn_external(
                f"logger {display_name!r} 已存在非本库配置的 handlers，本次配置会追加在"
                "现有 handlers 之后，可能出现重复输出；需要完全接管请传 "
                "force_reconfigure=True。"
            )

        if force_reconfigure:
            stale_handlers = logger.handlers[:]
            for handler in stale_handlers:
                logger.removeHandler(handler)
            # 路径/动态字段过滤器也必须重装，否则 root 或取值变更不会生效
            for f in list(logger.filters):
                if isinstance(f, (_PathFilter, _ContextFilter)):
                    logger.removeFilter(f)

        logger.setLevel(LOG_LEVEL_DICT[level])
        logger.propagate = propagate

        if need_relpath:
            logger.addFilter(_PathFilter(project_root))
        if declared:
            logger.addFilter(_ContextFilter(
                context_vars, context_providers, context_defaults
            ))

        # 目录只建一次；失败则跳过文件类输出，控制台仍然可用
        if fpath and (file_enabled or json_enabled):
            try:
                os.makedirs(fpath, exist_ok=True)
            except OSError as exc:
                _warn_external(f"日志目录创建失败，已跳过文件/JSON 输出: {exc}")
                file_enabled = False
                json_enabled = False
                config["file_enabled"] = False
                config["json_enabled"] = False

        _setup_console_handler(logger, console_enabled, console_format, datefmt,
                               style, path_display, console_color)
        _setup_file_handler(logger, file_enabled, fpath, name, fname,
                            file_format, datefmt, maxBytes, backupCount, encoding,
                            style, async_logging, async_queue_size, async_batch_size,
                            async_flush_interval, path_display)
        _setup_json_handler(logger, json_enabled, fpath, name, fname,
                            datefmt, maxBytes, backupCount, encoding,
                            async_logging, async_queue_size, async_batch_size,
                            async_flush_interval, tuple(sorted(declared)))
        _add_custom_handlers(logger, custom_handlers, async_logging,
                             async_queue_size, async_batch_size,
                             async_flush_interval)

        setattr(logger, _CONFIG_ATTR, config)

    # 关闭旧 handler 可能因异步队列排空而阻塞，必须放到锁外
    for handler in stale_handlers:
        handler.close()
    return logger
