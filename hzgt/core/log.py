# -*- coding: utf-8 -*-
"""统一日志配置。

``set_log`` 支持控制台/文件/JSON 三种输出、按大小轮转、路径显示策略、
自定义 handler、动态上下文字段与可选的异步队列。它只负责用最少的参数快速
拿到一个可用的 logger，不做采样、聚合之类的框架级功能。

动态字段通过 ``context_vars`` / ``context_providers`` 声明，格式里用
``%(字段名)s`` 引用，由库在运行时自动注入 LogRecord。

格式字符串里引用不存在的字段会在 ``set_log`` 调用时直接抛 ``ValueError``，
避免运行时 ``KeyError``。
"""

import logging
import os
import threading
from typing import Any, Callable, List, Literal, Mapping, Optional, Union

from ._internal.constants import LOG_LEVEL as LOG_LEVEL_CONST
from .decorator import vargs
from .fileop import ensure_dir
from ._internal.loghandlers import (
    _RESERVED_CONTEXT_NAMES,
    _PathFilter,
    _ContextFilter,
    _detect_project_root,
    _extract_format_fields,
    _validate_format_fields,
    _warn_external,
)
from ._internal.logsetup import (
    _setup_console_handler,
    _setup_file_handler,
    _setup_json_handler,
    _add_custom_handlers,
)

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

# 配置期全局锁：避免多线程同时重建 handler 导致日志丢失或重复
_CONFIG_LOCK = threading.Lock()
# 记录在 logger 上的配置快照，用于重复调用时比较参数差异
_CONFIG_ATTR = "_hzgt_log_config"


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
    创建或获取一个可直接使用的 logger，支持控制台 / 文件 / JSON 三种输出。

    默认行为（一行即可用）::

        logger = set_log("myapp", level="INFO")
        logger.info("hello")

    重复调用同名 logger 时**只会更新 ``level``**，其余参数若与已生效配置
    不一致会发出 ``UserWarning`` 并保持原配置；要应用新配置请传
    ``force_reconfigure=True``。文件 / JSON handler 创建失败不会中断配置，
    只发警告并继续返回 logger，控制台输出不受影响。

    **多进程提示**：``RotatingFileHandler`` 的轮转不跨进程安全，请让每个
    进程使用不同的 ``fname``，或改用外部轮转（如 logrotate）。

    **快速示例**：

    1) 基础用法（控制台 + 文件）::

        logger = set_log("myapp", fpath="logs", fname="app.log", level="INFO")

    2) 自定义控制台格式（``restrop`` 用于给字段着色 / 截断，可选）::

        from hzgt import set_log, restrop
        fmt = (
            restrop("%(asctime)s ", f=2) +
            restrop("%(levelname)-5s ", f=3) +
            "%(funcName)s:%(lineno)d | %(message)s"
        )
        logger = set_log("myapp", console_format=fmt)

    3) 给每条日志带上 ``request_id``（Web / 异步场景推荐）::

        from contextvars import ContextVar
        request_id = ContextVar("request_id", default="-")

        logger = set_log(
            "myapp",
            console_format="%(asctime)s [%(request_id)s] %(message)s",
            file_format="%(asctime)s [%(request_id)s] %(message)s",
            context_vars={"request_id": request_id},
            context_defaults={"request_id": "-"},
        )

        # 请求入口处设置，当前协程 / 线程内可见，跨请求互不污染
        request_id.set("abc-123")
        logger.info("handling request")   # 输出: ... [abc-123] handling request

    4) 需要精细控制 JSON 结构时，用 ``custom_handlers`` 自行挂 formatter，
       而不是依赖库参数::

        import logging
        handler = logging.FileHandler("logs/app.json.log")
        handler.setFormatter(MyJSONFormatter())
        logger = set_log("myapp", json_enabled=False, custom_handlers=[handler])

    5) 同名 logger 改配置::

        set_log("myapp", level="DEBUG")                    # 只改 level，其余忽略并告警
        set_log("myapp", level="DEBUG", force_reconfigure=True)  # 完全重配

    :param name: logger 名称；``None`` 表示配置 root logger
    :param fpath: 日志文件目录（默认 ``"logs"``）；开启文件 / JSON 输出时不可为空
    :param fname: 日志文件名；缺省依次取 ``name``、``"root"``
    :param level: 日志级别（默认 ``2`` 即 INFO），支持
        ``int`` / ``"DEBUG"`` / ``"INFO"`` / ``"WARN"`` / ``"ERROR"`` /
        ``"FATAL"`` 等别名，大小写不敏感


    :param console_enabled: 是否启用控制台输出
    :param console_format: 控制台格式字符串；``None`` 使用按 ``style`` 生成的
        默认格式，自定义则原样使用。``%(字段名)s`` 中的字段需已声明为
        标准属性或动态字段，否则 ``set_log`` 阶段直接抛 ``ValueError``
    :param console_color: 是否启用 ANSI 颜色；仅在未设置 ``NO_COLOR``
        且 ``stderr`` 是终端时才真正生效


    :param file_enabled: 是否启用文件输出
    :param file_format: 文件格式字符串；``None`` 或 ``""`` 都使用默认格式
    :param maxBytes: 单个日志文件最大字节数（默认 2 MB）
    :param backupCount: 轮转保留的备份文件数
    :param encoding: 文件编码（默认 ``"utf-8"``）
    :param json_enabled: 是否额外输出 JSON 日志。默认扁平结构，只含基础字段；
        需要筛选字段、改名或嵌套时，请用 ``custom_handlers`` 自定义 formatter


    :param datefmt: 时间格式（默认 ``"%Y-%m-%d %H:%M:%S"``）
    :param style: 默认格式风格，``"default"`` 或 ``"loguru"``
    :param path_display: 路径显示方式：

        - ``"filename"``：仅文件名
        - ``"relpath"``：相对 ``project_root`` 的路径
        - ``"abspath"``：绝对路径
        - ``"module"``：模块名（文件名去扩展名）

    :param project_root: 计算相对路径用的项目根目录；``None`` 时从当前目录向上
        查找 ``.git`` / ``pyproject.toml`` / ``setup.py``，找不到则用当前目录


    :param custom_handlers: 自定义 handler 列表，会追加在库内置 handler 之后。
        需要精细控制 JSON 结构、字段筛选、多目标输出时优先用此参数；
        其中的 ``logging.FileHandler`` 在 ``async_logging=True`` 时会被包装为
        异步写入


    格式字符串里用 ``%(字段名)s`` 引用，由库在运行时注入 ``LogRecord``。
    声明方式二选一（不要同名同时出现在两处）：

    - ``context_vars``：值为 ``contextvars.ContextVar``，适合 Web / 异步场景，
      每个协程 / 线程的值互相隔离
    - ``context_providers``：值为无参可调用对象，每条日志调用一次；适合
      ``socket.gethostname`` 这类轻量取值，避免数据库查询

    :param context_vars: 映射 ``{字段名: ContextVar}``；运行时由库调用
        ``var.get(None)`` 取值并注入
    :param context_providers: 映射 ``{字段名: () -> Any}``；每条日志调用一次，
        异常会被吞掉并退回默认值，不影响日志本身
    :param context_defaults: 动态字段未取到值时的兜底值，缺省为空串

    动态字段名不能与 logging 标准属性（如 ``name``、``levelname``）或 JSON
    保留键（如 ``timestamp``、``message``）重名，且必须是合法标识符。


    :param async_logging: 是否启用异步日志；``ERROR`` 及以上仍同步写，
        确保进程崩溃前的最后一条错误日志不滞留在队列里
    :param async_queue_size: 异步队列大小；满时丢弃最旧记录，并在首次
        和每 1000 次丢弃时向 ``stderr`` 提示
    :param async_batch_size: 异步批量写入的条数阈值
    :param async_flush_interval: 异步批量刷盘间隔（秒），必须大于 0


    :param force_reconfigure: 强制移除现有 handler / 过滤器并按本次参数重配
    :param propagate: 是否向父 logger 传递日志


    :return: 配置好的 ``logging.Logger``
    """
    if not fpath and (file_enabled or json_enabled):
        raise ValueError("file_enabled/json_enabled 为 True 时 fpath 不能为空")
    if async_flush_interval <= 0:
        raise ValueError("async_flush_interval 必须大于 0")

    # name 为空表示配置 root logger；fname 缺省时依次退回 name、"root"
    fname = fname or name or "root"
    fpath = os.fspath(fpath) if fpath else fpath

    # 动态字段：声明、命名与类型校验，确保格式校验能识别这些字段
    context_vars, context_providers, context_defaults, declared = \
        _validate_context_fields(context_vars, context_providers, context_defaults)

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

    return _apply_log_config(
        name=name, level=level, config=config, declared=declared,
        need_relpath=need_relpath, project_root=project_root,
        force_reconfigure=force_reconfigure)


def _validate_context_fields(context_vars, context_providers, context_defaults):
    """校验动态字段声明，返回规范化后的三个映射与字段集合。"""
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
    return context_vars, context_providers, context_defaults, declared


def _apply_log_config(name, level, config, declared, need_relpath,
                      project_root, force_reconfigure):
    """按配置字典安装 filters 与 handlers，并返回 logger。"""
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
        logger.propagate = config["propagate"]

        if need_relpath:
            logger.addFilter(_PathFilter(project_root))
        if declared:
            logger.addFilter(_ContextFilter(
                config["context_vars"], config["context_providers"],
                config["context_defaults"],
            ))

        # 目录只建一次；失败则跳过文件类输出，控制台仍然可用
        fpath = config["fpath"]
        if fpath and (config["file_enabled"] or config["json_enabled"]):
            try:
                ensure_dir(fpath)
            except OSError as exc:
                _warn_external(f"日志目录创建失败，已跳过文件/JSON 输出: {exc}")
                config["file_enabled"] = False
                config["json_enabled"] = False

        _setup_console_handler(
            logger, config["console_enabled"], config["console_format"],
            config["datefmt"], config["style"], config["path_display"],
            config["console_color"])
        _setup_file_handler(
            logger, config["file_enabled"], fpath, name, config["fname"],
            config["file_format"], config["datefmt"], config["maxBytes"],
            config["backupCount"], config["encoding"], config["style"],
            config["async_logging"], config["async_queue_size"],
            config["async_batch_size"], config["async_flush_interval"],
            config["path_display"])
        _setup_json_handler(
            logger, config["json_enabled"], fpath, name, config["fname"],
            config["datefmt"], config["maxBytes"], config["backupCount"],
            config["encoding"], config["async_logging"], config["async_queue_size"],
            config["async_batch_size"], config["async_flush_interval"],
            tuple(sorted(declared)))
        _add_custom_handlers(
            logger, config["custom_handlers"], config["async_logging"],
            config["async_queue_size"], config["async_batch_size"],
            config["async_flush_interval"])

        setattr(logger, _CONFIG_ATTR, config)

    # 关闭旧 handler 可能因异步队列排空而阻塞，必须放到锁外
    for handler in stale_handlers:
        handler.close()
    return logger
