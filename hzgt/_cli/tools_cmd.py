"""hzgt demos / install 命令。"""

import importlib.util
import subprocess
import sys

import click

from ..__version._extras import EXTRAS
from .base import __HELP_CTRL_SET_DICT
from .config import resolve_pip_index
from .console import console
from .help import CanvasCommand
from .live import LiveDashboard


@click.command(
    cls=CanvasCommand,
    context_settings={
        'help_option_names': ['-h', '--help'],
        'ignore_unknown_options': True,  # 未知选项原样转给具体 demo
    },
    epilog="",
)
@click.argument('name', required=False)
@click.argument('args', nargs=-1, type=click.UNPROCESSED)
def demos(name, args):
    """运行示例程序。

    \b
    hzgt demos                      列出可用 demo
    hzgt demo 1                     运行第 1 个 demo
    hzgt demos terminal             终端面板演示（Ctrl+C 退出）
    hzgt demos terminal --diagnose  只看终端环境诊断

    新增 demo 只需在 hzgt/demos/ 下添加模块并定义 run(argv)，无需注册。
    """
    from ..demos import available_demos

    names = available_demos()
    if not name:
        lines = [f"  {i}. {item}" for i, item in enumerate(names, 1)]
        lines += ["", "用法: hzgt demo <编号|名称> [参数]"]
        console.panel("可用 demo", lines)
        return

    if name.isdigit():
        number = int(name)
        if not 1 <= number <= len(names):
            console.error(f"编号超出范围: {name}（可用 1-{len(names)}）")
            raise SystemExit(2)
        name = names[number - 1]

    if name not in names:
        console.error(f"未知 demo: {name}；可用: {', '.join(names)}")
        raise SystemExit(2)

    from importlib import import_module
    module = import_module(f"..demos.{name}", __package__)
    entry = getattr(module, "run", None)
    if not callable(entry):
        console.error(f"demo {name!r} 未定义 run(argv) 入口")
        raise SystemExit(2)
    entry(list(args))


# =-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=
# hzgt install
# =-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=
@click.command(
    cls=CanvasCommand,
    context_settings={**__HELP_CTRL_SET_DICT, "ignore_unknown_options": True},
    epilog="",
)
@click.argument('extra', type=click.Choice(list(EXTRAS)), required=False)
@click.option('-n', '--dry-run', is_flag=True, help='只显示安装命令，不实际执行')
@click.argument('pip_args', nargs=-1, type=click.UNPROCESSED)
def install(extra, dry_run, pip_args):
    """把可选能力安装到当前 Python 环境。

    \b
    默认包索引按 命令行 -i > HZGT_INDEX_URL > 配置 pip.url_num（1-6 序号） > 清华源 解析。
    EXTRA 可选：mysql / pg / pg2 / mqtt / ftp / all
    hzgt install                     列出可用 EXTRA
    hzgt install mysql               安装 MySQL 驱动
    hzgt install all -U              额外参数原样传给 pip install
    hzgt install mysql -i https://pypi.org/simple   覆盖默认镜像

    \b
    除 EXTRA 外的参数都会透传给 pip install，例如 -U/--upgrade、--no-cache-dir；
    自己传了 -i/--index-url 时不再追加默认镜像。
    """
    if not extra:
        console.panel("可用 EXTRA", [
            f"  {key:<11} {' '.join(packages)}" for key, packages in EXTRAS.items()
        ])
        return

    packages = EXTRAS[extra]
    pip_args = list(pip_args)
    cmd = [sys.executable, '-m', 'pip', 'install', *packages]

    # 优先级：命令行显式 -i > HZGT_INDEX_URL > 用户配置 > 清华源
    has_index = any(
        arg in ('-i', '--index-url') or arg.startswith(('--index-url=', '-i='))
        for arg in pip_args
    )
    index_url = resolve_pip_index()
    if not has_index:
        cmd.extend(['-i', index_url])
    cmd.extend(pip_args)

    if dry_run:
        console.info(f"当前环境: {sys.executable}")
        console.info(f"包索引: {index_url}")
        console.info("将要安装: " + " ".join(packages))
        console.info("执行命令: " + " ".join(cmd))
        return

    if importlib.util.find_spec('pip') is None:
        console.error("当前环境没有 pip，无法安装依赖")
        raise SystemExit(1)

    live = LiveDashboard(f"安装 {extra}")
    with live:
        live.set_status([
            f"当前环境: {sys.executable}",
            f"将要安装: {' '.join(packages)}",
            f"执行命令: {' '.join(cmd)}",
        ])
        process = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
        )
        for line in process.stdout:
            live.push_log(line.rstrip())
        returncode = process.wait()

    if returncode != 0:
        console.error(f"安装失败，pip 退出码 {returncode}")
        raise SystemExit(returncode)
    console.success("安装完成。")


demo = CanvasCommand(
    "demo",
    context_settings=demos.context_settings,
    callback=demos.callback,
    params=list(demos.params),
    help=demos.help,
    epilog=demos.epilog,
)
