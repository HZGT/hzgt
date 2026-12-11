"""CLI 用户级配置。

配置保存在 ``~/.hzgt/config.ini``，使用 :func:`hzgt.config.ini.readini` /
:func:`~hzgt.config.ini.saveini` 读写。键以 ``section.key`` 形式对外暴露，
例如 ``pip.url_num``、``cli.max_logs``。
"""

from __future__ import annotations

import copy
import os
from pathlib import Path
from typing import Any

from ..core.fileop import ensure_dir
from ..config.ini import readini, saveini

CONFIG_DIR = Path.home() / ".hzgt"
CONFIG_FILE = CONFIG_DIR / "config.ini"
LOG_DIR = CONFIG_DIR / "logs"

TSINGHUA_INDEX = "https://pypi.tuna.tsinghua.edu.cn/simple"
PYPI_INDEX = "https://pypi.org/simple"

# 包索引候选；序号从 1 开始，顺序即 set 时展示的顺序
PIP_INDEXES: tuple[tuple[str, str], ...] = (
    ("清华源", TSINGHUA_INDEX),
    ("阿里云", "https://mirrors.aliyun.com/pypi/simple"),
    ("中科大", "https://pypi.mirrors.ustc.edu.cn/simple"),
    ("腾讯云", "https://mirrors.cloud.tencent.com/pypi/simple"),
    ("华为云", "https://repo.huaweicloud.com/repository/pypi/simple"),
    ("PyPI 官方", PYPI_INDEX),
)
DEFAULT_PIP_URL_NUM = 1

DEFAULTS: dict[str, dict[str, Any]] = {
    "pip": {"url_num": DEFAULT_PIP_URL_NUM},
    "cli": {"max_logs": 8},
    "logs": {"lines": 20},
    "upgrade": {"pre": False},
}

# 键 -> (类型, 说明)，同时用于 get 列表和 set/reset 校验
KEYS: dict[str, tuple[type, str]] = {
    "pip.url_num": (
        int,
        f"install / upgrade 使用的包索引序号（1-{len(PIP_INDEXES)}）；"
        f"1=清华源（默认），{len(PIP_INDEXES)}=PyPI 官方（原生）",
    ),
    "cli.max_logs": (int, "长驻命令画布日志区保留的最大行数（1-50）"),
    "logs.lines": (int, "hzgt logs <组件> 未指定 -n 时默认显示的最后行数"),
    "upgrade.pre": (bool, "hzgt upgrade 时是否允许安装预发布版本（true/false）"),
}


def pip_index_items() -> list[tuple[int, str, str]]:
    """返回 ``(序号, 源名称, 地址)`` 列表，序号从 1 开始。"""
    return [(num, name, url) for num, (name, url) in enumerate(PIP_INDEXES, 1)]


def _index_key(url: Any) -> str:
    return str(url).strip().rstrip("/").lower()


def pip_index_num_by_url(url: str) -> int | None:
    """按地址查找已收录的序号；未收录时返回 ``None``。"""
    target = _index_key(url)
    for num, _, item in pip_index_items():
        if _index_key(item) == target:
            return num
    return None


def _valid_index_num(num: Any) -> int:
    try:
        value = int(num)
    except (TypeError, ValueError):
        return DEFAULT_PIP_URL_NUM
    if not 1 <= value <= len(PIP_INDEXES):
        return DEFAULT_PIP_URL_NUM
    return value


def pip_index_url(num: Any) -> str:
    """把序号转换为索引地址；越界或非法序号回退默认源。"""
    return PIP_INDEXES[_valid_index_num(num) - 1][1]


def pip_index_name(num: Any) -> str:
    """把序号转换为源名称；越界或非法序号回退默认源。"""
    return PIP_INDEXES[_valid_index_num(num) - 1][0]


def _pip_index_comment(current: int) -> str:
    """生成 config.ini 中 pip.url_num 的完整候选说明。"""
    current = _valid_index_num(current)
    lines = [
        f"# 当前序号: {current}（{pip_index_name(current)}）",
        "# 包索引序号（install / upgrade 使用）：",
    ]
    for num, name, url in pip_index_items():
        tags = []
        if num == DEFAULT_PIP_URL_NUM:
            tags.append("默认")
        if _index_key(url) == _index_key(PYPI_INDEX):
            tags.append("原生")
        if num == current:
            tags.append("当前")
        tag_text = f"（{'、'.join(tags)}）" if tags else ""
        lines.append(f"#   {num} = {name}{tag_text}  {url}")
    lines.append("# 修改: hzgt set pip.url_num   # 按提示输入序号")
    return "\n".join(lines)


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
    "pip": "# [pip] install / upgrade 使用的包索引（按序号选择）",
    "cli": "# [cli] 命令行显示相关的通用设置",
    "logs": "# [logs] 日志查看相关的默认值",
    "upgrade": "# [upgrade] hzgt 自升级相关设置",
}

_KEY_COMMENTS = {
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
            full = f"{section}.{key}"
            if full == "pip.url_num":
                try:
                    current = int(stripped.split("=", 1)[1].strip())
                except ValueError:
                    current = DEFAULT_PIP_URL_NUM
                out.append(_pip_index_comment(current))
            else:
                comment = _KEY_COMMENTS.get(full)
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
    legacy_url = None
    if CONFIG_FILE.is_file():
        try:
            raw = readini(str(CONFIG_FILE))
            pip_section = raw.get("pip")
            if isinstance(pip_section, dict):
                # 兼容旧版 pip.url：能匹配候选源时转换为序号
                legacy_url = pip_section.pop("url", None)
                if legacy_url is not None and "url_num" not in pip_section:
                    number = pip_index_num_by_url(str(legacy_url))
                    if number is not None:
                        pip_section["url_num"] = number
            _merge(config, raw)
        except Exception as exc:
            _warn(f"配置文件读取失败，已使用默认值: {exc}")
    _validate(config)
    if legacy_url is not None:
        _warn("配置项 pip.url 已改为 pip.url_num（按序号选择），"
              "可用 hzgt set pip.url_num 重新设置")
    return config


def save_config(config: dict) -> None:
    """把配置写回 ``~/.hzgt/config.ini``，并补回详细注释。"""
    saveini(str(CONFIG_FILE), config)
    try:
        text = CONFIG_FILE.read_text(encoding="utf-8")
        CONFIG_FILE.write_text(_decorate_config(text), encoding="utf-8")
    except OSError:
        pass


def ensure_dirs() -> None:
    """确保用户目录 ``~/.hzgt`` 与日志目录存在。"""
    ensure_dir(CONFIG_DIR)
    ensure_dir(LOG_DIR)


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
        try:
            number = int(str(value).strip())
        except ValueError:
            if key == "pip.url_num":
                raise ValueError(f"{key} 需要 1-{len(PIP_INDEXES)} 的序号")
            raise
        if key == "pip.url_num" and not 1 <= number <= len(PIP_INDEXES):
            raise ValueError(f"{key} 需要 1-{len(PIP_INDEXES)} 的序号")
        return number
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
    """按 ``显式参数 > HZGT_INDEX_URL > 配置 pip.url_num > 清华源`` 的顺序取索引。"""
    if explicit:
        return explicit
    env = os.environ.get("HZGT_INDEX_URL")
    if env:
        return env
    return pip_index_url(get_value("pip.url_num"))
