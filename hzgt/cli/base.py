"""CLI 公共辅助：服务统计、包索引与模块检测。"""

import importlib.util
import time
from typing import Optional

from .config import (
    DEFAULT_PIP_URL_NUM,
    PYPI_INDEX,
    _index_key,
    pip_index_items,
)

__HELP_CTRL_SET_DICT = {'help_option_names': ['-h', '--help']}


class ExitSubshell(Exception):
    """请求退出 hzgt 交互式子环境（用于升级等需要重启的场景）。"""


def _elapsed_text(started: float) -> str:
    """把单调时钟差格式化成 ``HH:MM:SS``。"""
    seconds = max(0, int(time.monotonic() - started))
    hours, rest = divmod(seconds, 3600)
    minutes, secs = divmod(rest, 60)
    return f"{hours:02d}:{minutes:02d}:{secs:02d}"


def _server_stats(server, started: float) -> list[str]:
    """读取文件服务器的请求/上传计数，供画布统计区刷新。"""
    requests = getattr(server, "request_count", 0)
    uploads = getattr(server, "upload_count", 0)
    return [f"请求: {requests}    上传: {uploads}    运行: {_elapsed_text(started)}"]


def _close_server(server, *, started: bool = False) -> None:
    """关闭服务器。

    只有 ``serve_forever`` 已经启动过才能调用 ``shutdown()``：Python 的
    ``BaseServer.shutdown`` 在循环从未启动时会永久等待事件，造成卡死。
    """
    if server is None:
        return
    if started:
        try:
            server.shutdown()
        except Exception:
            pass
    try:
        server.server_close()
    except Exception:
        pass


def module_installed(name: str) -> bool:
    """判断模块是否已安装（只查 spec，不实际导入）。"""
    try:
        return importlib.util.find_spec(name) is not None
    except (ImportError, ValueError):
        return False


def _pip_index_choice_lines(current: Optional[int] = None) -> list[str]:
    """生成包索引候选列表，标注默认源、原生源与当前选择。"""
    lines = []
    native = _index_key(PYPI_INDEX)
    for num, name, url in pip_index_items():
        tags = []
        if num == DEFAULT_PIP_URL_NUM:
            tags.append("默认")
        if _index_key(url) == native:
            tags.append("原生")
        if num == current:
            tags.append("当前")
        suffix = f"（{'、'.join(tags)}）" if tags else ""
        lines.append(f"{num:>2}. {name}{suffix}  {url}")
    return lines
