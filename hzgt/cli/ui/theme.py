"""终端配色表（库内部）。

所有颜色集中放在包内 ``resources/cli/theme.ini``，值就是 ``restrop`` 的 ``m/f/b``
参数。修改 ini 后下一次调用会自动重新加载（按文件修改时间缓存）。
"""

from __future__ import annotations

import copy
from pathlib import Path
from typing import Any

from ...core.strop import restrop
from ...config.ini import readini

THEME_FILE = Path(__file__).resolve().parents[2] / "resources" / "cli" / "theme.ini"

# 文件缺失或损坏时的兜底配色，保证命令仍可正常显示
_DEFAULTS: dict[str, dict[str, dict[str, int]]] = {
    "common": {
        "frame": {"f": 6},
        "title": {"f": 6, "m": 1},
        "header": {"f": 7, "m": 1},
        "muted": {"f": 7},
        "value": {"f": 7},
        "path": {"f": 4},
        "size": {"f": 3},
        "index": {"f": 6},
        "ok": {"f": 2},
        "warn": {"f": 3},
        "error": {"f": 1},
        "prompt": {"f": 6, "m": 1},
        "help_key": {"f": 6},
        "help_command": {"f": 2},
    },
    "ips": {
        "index": {"f": 6},
        "iface": {"f": 7, "m": 1},
        "ipv4": {"f": 2},
        "ipv6": {"f": 6},
        "mac": {"f": 3},
        "summary": {"f": 7},
    },
    "logs": {
        "path": {"f": 4},
        "size": {"f": 3},
        "line": {"f": 7},
        "file": {"f": 4},
    },
    "doctor": {
        "ok": {"f": 2},
        "warn": {"f": 3},
        "skip": {"f": 7},
        "label": {"f": 7, "m": 1},
    },
    "status": {
        "label": {"f": 6, "m": 1},
        "value": {"f": 7},
        "path": {"f": 4},
    },
    "ftps": {
        "user": {"f": 2},
        "dir": {"f": 4},
        "perm": {"f": 3},
        "cmd": {"f": 6, "m": 1},
    },
    "server": {
        "url": {"f": 4},
        "dir": {"f": 4},
        "stat": {"f": 7},
        "exit": {"f": 3, "m": 1},
    },
}

_cache: dict[str, Any] = {"mtime": None, "data": None}


def _parse_params(value: Any) -> dict[str, int]:
    """把 ``"f=4,m=1"`` 解析成 ``{"f": 4, "m": 1}``。"""
    params: dict[str, int] = {}
    for part in str(value).split(","):
        key, separator, raw = part.partition("=")
        if not separator:
            continue
        key = key.strip()
        if key not in ("m", "f", "b"):
            continue
        try:
            params[key] = int(raw.strip())
        except ValueError:
            continue
    return params


def load_theme() -> dict[str, dict[str, dict[str, int]]]:
    """读取配色文件；按 mtime 缓存，编辑后自动生效。"""
    try:
        mtime = THEME_FILE.stat().st_mtime
    except OSError:
        mtime = None

    if _cache["mtime"] == mtime and _cache["data"] is not None:
        return _cache["data"]

    theme = copy.deepcopy(_DEFAULTS)
    if mtime is not None:
        try:
            data = readini(str(THEME_FILE))
        except Exception:
            data = {}
        for section, items in data.items():
            if not isinstance(items, dict):
                continue
            target = theme.setdefault(str(section), {})
            for key, value in items.items():
                target[str(key)] = _parse_params(value)

    _cache["mtime"] = mtime
    _cache["data"] = theme
    return theme


def params_for(key: str, section: str = "common") -> dict[str, int]:
    """取某个文本属性的 restrop 参数。"""
    theme = load_theme()
    return theme.get(section, {}).get(key) or theme.get("common", {}).get(key) or {}


def apply_style(text: str, key: str, section: str = "common") -> str:
    """按配色表给文本套上 restrop；没有配置时原样返回。"""
    params = params_for(key, section)
    if not params:
        return str(text)
    kwargs = dict(params)
    # restrop 未指定背景时默认 0（黑底）；这里改为 9（默认背景），
    # 避免在浅色终端上出现一块块黑底。
    kwargs.setdefault("b", 9)
    return restrop(str(text), **kwargs)
