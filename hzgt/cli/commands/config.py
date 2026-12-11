"""hzgt set / get / reset 命令。"""

import click

from ..base import __HELP_CTRL_SET_DICT, _pip_index_choice_lines
from ..config import (
    CONFIG_FILE,
    DEFAULT_PIP_URL_NUM,
    KEYS,
    PIP_INDEXES,
    PYPI_INDEX,
    flat_items,
    get_value,
    pip_index_name,
    pip_index_num_by_url,
    pip_index_url,
    reset_all,
    reset_value,
    set_value,
)
from ..ui.console import console
from ..ui.help import CanvasCommand


def _unknown_key(key: str):
    console.error(f"未知配置项: {key}")
    console.write("可用配置项:")
    for name, (_, description) in KEYS.items():
        console.write(f"  {name:<14} {description}")
    raise SystemExit(2)


@click.command(name="set", cls=CanvasCommand, context_settings=__HELP_CTRL_SET_DICT, epilog="")
@click.argument("key")
@click.argument("value", required=False)
def set_cmd(key, value):
    """设置用户配置（保存到 ~/.hzgt/config.ini）。

    \b
    示例:
      hzgt set pip.url_num          # 列出可用源，输入序号
      hzgt set pip.url_num 2        # 直接选择 2 号源
      hzgt set cli.max_logs 12
      hzgt set upgrade.pre true
    """
    if key not in KEYS:
        _unknown_key(key)

    if key == "pip.url_num":
        current = get_value(key) or DEFAULT_PIP_URL_NUM
        if value is None:
            if not console.is_tty:
                console.error(f"非交互环境请直接传入序号: hzgt set pip.url_num <1-{len(PIP_INDEXES)}>")
                raise SystemExit(1)
            console.panel("可用包索引", _pip_index_choice_lines(current))
            value = click.prompt(
                f"请输入序号 1-{len(PIP_INDEXES)}",
                type=click.IntRange(1, len(PIP_INDEXES)),
                default=current,
                show_default=True,
            )
        try:
            result = set_value(key, value)
        except ValueError as exc:
            console.error(str(exc))
            raise SystemExit(2)
        console.success(f"{key} = {result}（{pip_index_name(result)}）")
        console.write(f"地址: {pip_index_url(result)}")
        console.write(f"配置文件: {CONFIG_FILE}")
        return

    if value is None:
        console.error(f"请为 {key} 提供值")
        raise SystemExit(2)
    try:
        result = set_value(key, value)
    except ValueError as exc:
        console.error(str(exc))
        raise SystemExit(2)
    console.success(f"{key} = {result}")
    console.write(f"配置文件: {CONFIG_FILE}")


@click.command(name="get", cls=CanvasCommand, context_settings=__HELP_CTRL_SET_DICT, epilog="")
@click.argument("key", required=False)
def get_cmd(key):
    """读取用户配置，并说明每个配置项的作用。

    \b
    hzgt get              列出全部配置（含说明与默认值）
    hzgt get pip.url_num  只读取当前包索引序号及对应源
    """

    def _fmt(value) -> str:
        return str(value).lower() if isinstance(value, bool) else str(value)

    def _describe(name: str, value, fallback) -> list[str]:
        if name == "pip.url_num":
            native_num = pip_index_num_by_url(PYPI_INDEX)
            return [
                console.style(name, "path", "status") + " = " + _fmt(value),
                f"  当前源: {pip_index_name(value)}",
                f"  地址: {pip_index_url(value)}",
                f"  默认源: {DEFAULT_PIP_URL_NUM}. {pip_index_name(DEFAULT_PIP_URL_NUM)}"
                f"（{pip_index_url(DEFAULT_PIP_URL_NUM)}）",
                f"  原生源: {native_num}. {pip_index_name(native_num)}（{PYPI_INDEX}）",
                "  可选源:",
                *[f"    {item}" for item in _pip_index_choice_lines(int(value))],
            ]
        description = KEYS[name][1]
        suffix = "（当前就是默认值）" if value == fallback else ""
        return [
            console.style(name, "path", "status") + " = " + _fmt(value),
            f"  说明: {description}",
            f"  默认: {_fmt(fallback)}{suffix}",
        ]

    if key:
        if key not in KEYS:
            _unknown_key(key)
        _, value, fallback = next(item for item in flat_items() if item[0] == key)
        lines = _describe(key, value, fallback)
        lines += ["", f"配置文件: {CONFIG_FILE}"]
        console.panel(f"配置 · {key}", lines)
        return

    lines: list[str] = []
    for name, value, fallback in flat_items():
        lines.extend(_describe(name, value, fallback))
        lines.append("")
    lines.append(f"配置文件: {CONFIG_FILE}")
    console.panel("HZGT 配置", lines)


@click.command(name="reset", cls=CanvasCommand, context_settings=__HELP_CTRL_SET_DICT, epilog="")
@click.argument("key", required=False)
@click.option("-y", "--yes", is_flag=True, help="跳过确认")
def reset_cmd(key, yes):
    """把用户配置恢复为默认值（会先确认）。

    \b
    hzgt reset                恢复全部默认配置
    hzgt reset pip.url_num    只恢复默认包索引（1=清华源）
    hzgt reset -y             跳过确认
    """
    if key and key not in KEYS:
        _unknown_key(key)

    target = key or "全部配置"
    if not yes:
        if not console.is_tty:
            console.error("非交互环境请加 -y 确认重置")
            raise SystemExit(1)
        click.confirm(f"确认将 {target} 恢复为默认值？", abort=True)

    if key:
        value = reset_value(key)
        tip = f"（{pip_index_name(value)}）" if key == "pip.url_num" else ""
        console.success(f"{key} 已恢复默认值: {value}{tip}")
        return

    reset_all()
    console.success(f"已恢复全部默认配置（{CONFIG_FILE} 已删除）")
