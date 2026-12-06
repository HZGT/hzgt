"""traceback 裁剪工具。

只保留项目 / hzgt 自身的调用帧，把 ``site-packages`` 和标准库的堆栈折叠成
一行提示；异常链和异常消息完整保留。
"""

from __future__ import annotations

import os
import sysconfig
import traceback
from pathlib import Path
from typing import Iterable

_STDLIB = os.path.realpath(sysconfig.get_paths().get("stdlib", ""))
_EXCLUDE_DIRS = ("site-packages", "dist-packages")


def _real(path: str) -> str:
    return os.path.realpath(os.path.abspath(path))


def _in_roots(filename: str, roots: Iterable[str]) -> bool:
    path = _real(filename)
    return any(path == root or path.startswith(root + os.sep) for root in roots)


def _is_library(filename: str) -> bool:
    path = _real(filename)
    parts = Path(path).parts
    return (
        any(part in parts for part in _EXCLUDE_DIRS)
        or path == _STDLIB
        or path.startswith(_STDLIB + os.sep)
    )


def _keep_frame(frame: traceback.FrameSummary, roots: Iterable[str]) -> bool:
    return _in_roots(frame.filename, roots) or not _is_library(frame.filename)


def _format_one(exc: BaseException, roots: list[str]) -> str:
    tb = exc.__traceback__
    try:
        frames = list(traceback.extract_tb(tb)) if tb else []
    except Exception:
        frames = []

    kept = [frame for frame in frames if _keep_frame(frame, roots)]
    if frames and not kept:
        # 全部来自第三方时保留最后几帧，避免输出没有定位价值。
        kept = frames[-3:]

    omitted = len(frames) - len(kept)
    out: list[str] = []
    if frames:
        out.append("Traceback (most recent call last):\n")
        if omitted:
            out.append(f"  ... {omitted} frame(s) from third-party/stdlib omitted ...\n")
        out.extend(traceback.format_list(kept))
    out.append("".join(traceback.format_exception_only(type(exc), exc)))
    return "".join(out)


def format_exception(exc: BaseException, project_roots: Iterable[str] | None = None) -> str:
    """返回裁剪后的 traceback 文本。"""
    if project_roots is None:
        package_root = str(Path(__file__).resolve().parents[1])
        project_roots = [package_root, os.getcwd()]
    roots = [_real(root) for root in project_roots]
    seen: set[int] = set()

    def walk(error: BaseException) -> str:
        if id(error) in seen:
            return ""
        seen.add(id(error))

        parts: list[str] = []
        cause = error.__cause__
        context = error.__context__
        if cause is not None:
            parts.append(walk(cause))
            parts.append("\nThe above exception was the direct cause of the following exception:\n\n")
        elif context is not None and not error.__suppress_context__:
            parts.append(walk(context))
            parts.append("\nDuring handling of the above exception, another exception occurred:\n\n")

        parts.append(_format_one(error, roots))
        return "".join(parts)

    return walk(exc)
