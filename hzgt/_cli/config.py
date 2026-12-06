"""CLI 用户级配置。

配置保存在 ``~/.hzgt/config.ini``，使用 :func:`hzgt.tools.ini.readini` /
:func:`~hzgt.tools.ini.saveini` 读写。键以 ``section.key`` 形式对外暴露，
例如 ``pip.url``、``cli.max_logs``。
"""

from __future__ import annotations

import copy
import os
from pathlib import Path
from typing import Any

from ..tools.ini import readini, saveini

CONFIG_DIR = Path.home() / ".hzgt"
CONFIG_FILE = CONFIG_DIR / "config.ini"
LOG_DIR = CONFIG_DIR / "logs"

TSINGHUA_INDEX = "https://pypi.tuna.tsinghua.edu.cn/simple"

DEFAULTS: dict[str, dict[str, Any]] = {
    "pip": {"url": TSINGHUA_INDEX},
    "cli": {"max_logs": 8},
    "logs": {"lines": 20},
    "upgrade": {"pre": False},
}

# 键 -> (类型, 说明)，同时用于 get 列表和 set/reset 校验
KEYS: dict[str, tuple[type, str]] = {
    "pip.url": (str, "install 和 upgrade 使用的 Python 包索引地址；默认清华源"),
    "cli.max_logs": (int, "长驻命令画布日志区保留的最大行数（1-50）"),
    "logs.lines": (int, "hzgt logs <组件> 未指定 -n 时默认显示的最后行数"),
    "upgrade.pre": (bool, "hzgt upgrade 时是否允许安装预发布版本（true/false）"),
}

# ---- 写入 config.ini 时自动附加的注释（saveini 本身不保存注释） ----
_FILE_HEADER = """\
# ============================================================================
# hzgt 用户配置
#
# 位置: ~/.hzgt/config.ini
# 修改: hzgt set <键> <值>   /   hzgt reset <键>   /   直接编辑本文件
# 查看: hzgt get [键]
# 修改后下一次执行 hzgt 命令自动生效。
# ============================================================================
"""

_SECTION_COMMENTS = {
    "pip": "# [pip] install / upgrade 使用的包索引",
    "cli": "# [cli] 命令行显示相关的通用设置",
    "logs": "# [logs] 日志查看相关的默认值",
    "upgrade": "# [upgrade] hzgt 自升级相关设置",
}

_KEY_COMMENTS = {
    "pip.url": "# 包索引地址。install 和 upgrade 默认使用；也可用 -i 或 HZGT_INDEX_URL 临时覆盖",
    "cli.max_logs": "# 画布日志区保留的最大行数，范围 1-50；越大占用屏幕越多",
    "logs.lines": "# hzgt logs <组件> 不写 -n 时默认显示的最后行数；例如 20",
    "upgrade.pre": "# 升级时是否允许预发布版本：true 允许，false 只升级正式版",
}


def _decorate_config(text: str) -> str:
    """给 saveini 输出的纯 ini 文本重新加上详细注释。"""
    out: list[str] = [_FILE_HEADER]
    section = ""
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("[") and stripped.endswith("]"):
            section = stripped[1:-1]
            comment = _SECTION_COMMENTS.get(section)
            if comment:
                if out and out[-1].strip():
                    out.append("")
                out.append(comment)
        elif "=" in stripped:
            key = stripped.split("=", 1)[0].strip()
            comment = _KEY_COMMENTS.get(f"{section}.{key}")
            if comment:
                out.append(comment)
        out.append(line)
    return "\n".join(out) + "\n"

_TRUE = {"1", "true", "yes", "on", "y", "t"}
_FALSE = {"0", "false", "no", "off", "n", "f"}


def default_config() -> dict:
    """返回默认配置的独立副本。"""
    return copy.deepcopy(DEFAULTS)


def _merge(base: dict, override: dict) -> None:
    """把文件中读到的值合并进默认结构；未知键原样保留，避免保存时丢失。"""
    for key, value in override.items():
        if key not in base:
            base[key] = value
            continue
        if isinstance(base[key], dict) and isinstance(value, dict):
            _merge(base[key], value)
        else:
            base[key] = value


_WARNED: set[str] = set()


def _warn(message: str) -> None:
    """输出配置警告；同一条消息每个进程只提示一次。"""
    if message in _WARNED:
        return
    _WARNED.add(message)
    try:
        from .console import console
    except Exception:
        return
    console.warn(message)


def load_config() -> dict:
    """读取用户配置；文件不存在、损坏或类型错误时回退默认值。"""
    config = default_config()
    if CONFIG_FILE.is_file():
        try:
            _merge(config, readini(str(CONFIG_FILE)))
        except Exception as exc:
            _warn(f"配置文件读取失败，已使用默认值: {exc}")
    _validate(config)
    return config


def save_config(config: dict) -> None:
    """把配置写回 ``~/.hzgt/config.ini``，并补回详细注释。"""
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    saveini(str(CONFIG_FILE), config)
    try:
        text = CONFIG_FILE.read_text(encoding="utf-8")
        CONFIG_FILE.write_text(_decorate_config(text), encoding="utf-8")
    except OSError:
        pass


def ensure_dirs() -> None:
    """确保用户目录 ``~/.hzgt`` 与日志目录存在。"""
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    LOG_DIR.mkdir(parents=True, exist_ok=True)


def _split(key: str) -> tuple[str, str]:
    section, _, name = key.partition(".")
    return section, name


def get_value(key: str, config: dict | None = None) -> Any:
    """读取 ``section.key`` 的值。"""
    section, name = _split(key)
    config = config if config is not None else load_config()
    return config.get(section, {}).get(name)


def _coerce(key: str, value: Any) -> Any:
    kind = KEYS[key][0]
    if kind is bool:
        if isinstance(value, bool):
            return value
        text = str(value).strip().lower()
        if text in _TRUE:
            return True
        if text in _FALSE:
            return False
        raise ValueError(f"{key} 需要布尔值（true/false）")
    if kind is int:
        return int(str(value).strip())
    return str(value)


def _validate(config: dict) -> None:
    """校验已知键的类型；非法值回退默认值并提示用户。"""
    for key in KEYS:
        section, name = _split(key)
        default = DEFAULTS[section][name]
        try:
            config[section][name] = _coerce(key, config[section][name])
        except (TypeError, ValueError):
            config[section][name] = default
            _warn(f"配置项 {key} 的值无效，已使用默认值 {default!r}；可用 hzgt set {key} <值> 修正")


def set_value(key: str, value: Any) -> Any:
    """设置并保存单个键，返回实际写入的值。"""
    if key not in KEYS:
        raise KeyError(key)
    config = load_config()
    section, name = _split(key)
    converted = _coerce(key, value)
    config.setdefault(section, {})[name] = converted
    save_config(config)
    return converted


def reset_value(key: str) -> Any:
    """把单个键恢复为默认值并保存。"""
    if key not in KEYS:
        raise KeyError(key)
    config = load_config()
    section, name = _split(key)
    default = DEFAULTS[section][name]
    config.setdefault(section, {})[name] = default
    save_config(config)
    return default


def reset_all() -> None:
    """删除用户配置文件，恢复全部默认值。"""
    if CONFIG_FILE.is_file():
        CONFIG_FILE.unlink()


def flat_items(config: dict | None = None) -> list[tuple[str, Any, Any]]:
    """返回 ``(键, 当前值, 默认值)`` 列表，供 get 展示。"""
    config = config if config is not None else load_config()
    items = []
    for key in KEYS:
        section, name = _split(key)
        items.append((key, config.get(section, {}).get(name), DEFAULTS[section][name]))
    return items


def resolve_pip_index(explicit: str | None = None) -> str:
    """按 ``显式参数 > HZGT_INDEX_URL > 用户配置 > 清华源`` 的顺序取索引。"""
    if explicit:
        return explicit
    env = os.environ.get("HZGT_INDEX_URL")
    if env:
        return env
    value = get_value("pip.url")
    return str(value) if value else TSINGHUA_INDEX
