# -*- coding: utf-8 -*-
"""日志 handler 装配辅助（core 内部实现）。

由 :func:`hzgt.core.log.set_log` 调用，负责控制台/文件/JSON/自定义 handler
的创建与异步包装，不属于对外公开 API。
"""

import logging
import os
from logging.handlers import RotatingFileHandler

from ..fileop import ensure_file, ensure_suffix
from .loghandlers import (
    _AsyncLogHandler,
    _JSONFormatter,
    _build_format,
    _console_color_enabled,
    _get_path_format_attr,
    _warn_external,
)


def _setup_console_handler(logger, console_enabled, console_format, datefmt,
                           style, path_display, console_color=False):
    """给 logger 添加控制台 handler；``console_enabled=False`` 时直接返回。"""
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
    """给 logger 添加轮转文件 handler；初始化失败时只告警，不影响控制台输出。"""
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
    """给 logger 添加 JSON 文件 handler；初始化失败时只告警。"""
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
    """把调用方传入的 handler 挂到 logger 上；文件 handler 可按需包装为异步。"""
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
