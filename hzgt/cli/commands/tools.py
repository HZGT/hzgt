"""hzgt demos / install 命令。"""

import importlib.metadata
import re
import subprocess
import sys

import click

from ...__version._extras import EXTRAS
from ..base import __HELP_CTRL_SET_DICT, module_installed
from ..config import resolve_pip_index
from ..ui.console import console
from ..ui.help import CanvasCommand
from ..ui.live import LiveDashboard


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
    from ...demos import available_demos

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
    module = import_module(f"...demos.{name}", __package__)
    entry = getattr(module, "run", None)
    if not callable(entry):
        console.error(f"demo {name!r} 未定义 run(argv) 入口")
        raise SystemExit(2)
    entry(list(args))


# =-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=
# hzgt install / del
# =-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=
_EXTRA_MODULES = {
    "mysql": ("pymysql", "cryptography"),
    "pg": ("psycopg",),
    "pg2": ("psycopg2",),
    "mqtt": ("paho",),
    "ftp": ("pyftpdlib",),
    "all": ("pymysql", "cryptography", "psycopg2", "paho", "pyftpdlib"),
}


def _missing_modules(extra: str) -> list[str]:
    """返回 EXTRA 在当前环境中缺失的模块名。"""
    return [
        name for name in _EXTRA_MODULES[extra]
        if not module_installed(name)
    ]


def _distribution_name(requirement: str) -> str:
    """从 ``psycopg[binary]>=3.1`` 这类依赖串中取出分发名。"""
    return re.split(r"[<>=!~\[;\s]", requirement, maxsplit=1)[0]


def _is_distribution_installed(name: str) -> bool:
    try:
        importlib.metadata.distribution(name)
        return True
    except importlib.metadata.PackageNotFoundError:
        return False


def _run_pip(cmd: list[str], title: str, status: list[str]) -> int:
    """用画布实时显示 pip 输出，返回退出码。"""
    live = LiveDashboard(title)
    with live:
        live.set_status(status)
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
        return process.wait()


@click.command(
    cls=CanvasCommand,
    context_settings={**__HELP_CTRL_SET_DICT, "ignore_unknown_options": True},
    epilog="",
)
@click.argument('extra', type=click.Choice(list(EXTRAS)), required=False)
@click.option('-n', '--dry-run', is_flag=True, help='只显示安装命令，不实际执行')
@click.option('-fr', '--force_reinstall', is_flag=True,
              help='即使已安装也强制重新安装')
@click.argument('pip_args', nargs=-1, type=click.UNPROCESSED)
def install(extra, dry_run, force_reinstall, pip_args):
    """把可选能力安装到当前 Python 环境。

    \b
    默认包索引按 命令行 -i > HZGT_INDEX_URL > 配置 pip.url_num（1-6 序号） > 清华源 解析。
    EXTRA 可选：mysql / pg / pg2 / mqtt / ftp / all
    hzgt install                     列出可用 EXTRA
    hzgt install mysql               安装 MySQL 驱动
    hzgt install mysql -fr           已安装时强制重新安装
    hzgt install all -U              额外参数原样传给 pip install
    hzgt install mysql -i https://pypi.org/simple   覆盖默认镜像
    hzgt del mysql                   卸载 MySQL 驱动

    \b
    除 EXTRA 外的参数都会透传给 pip install，例如 -U/--upgrade、--no-cache-dir；
    自己传了 -i/--index-url 时不再追加默认镜像。
    """
    if not extra:
        lines = [
            f"  {key:<11} {' '.join(packages)}" for key, packages in EXTRAS.items()
        ]
        lines += ["", "卸载: hzgt del <extra>"]
        console.panel("可用 EXTRA", lines)
        return

    packages = EXTRAS[extra]
    missing = _missing_modules(extra)
    if not dry_run and not force_reinstall and not missing:
        console.success(f"{extra} 依赖已安装，可直接使用。")
        console.info("如需强制重新安装，请加 -fr/--force_reinstall。")
        return

    pip_args = list(pip_args)
    cmd = [sys.executable, '-m', 'pip', 'install', *packages]
    if force_reinstall:
        cmd.append('--force-reinstall')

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

    if not module_installed('pip'):
        console.error("当前环境没有 pip，无法安装依赖")
        raise SystemExit(1)

    returncode = _run_pip(cmd, f"安装 {extra}", [
        f"当前环境: {sys.executable}",
        f"将要安装: {' '.join(packages)}",
        f"执行命令: {' '.join(cmd)}",
    ])

    if returncode != 0:
        console.error(f"安装失败，pip 退出码 {returncode}")
        raise SystemExit(returncode)
    console.success("安装完成。")


@click.command(
    "del",
    cls=CanvasCommand,
    context_settings=__HELP_CTRL_SET_DICT,
    epilog="",
)
@click.argument("extra", type=click.Choice(list(EXTRAS)))
@click.option("-n", "--dry-run", is_flag=True, help="只显示卸载命令，不实际执行")
def delete(extra, dry_run):
    """卸载 hzgt install 安装的可选依赖。

    \b
    hzgt del mysql       卸载 MySQL 驱动
    hzgt del all         卸载全部可选依赖
    hzgt del mqtt -n     只显示将执行的卸载命令
    """
    distributions = list(dict.fromkeys(
        _distribution_name(item) for item in EXTRAS[extra]
    ))
    installed = [
        name for name in distributions if _is_distribution_installed(name)
    ]
    if not installed:
        console.info(f"{extra} 依赖未安装，无需卸载。")
        return

    cmd = [sys.executable, "-m", "pip", "uninstall", "-y", *installed]
    if dry_run:
        console.info("将要卸载: " + " ".join(installed))
        console.info("执行命令: " + " ".join(cmd))
        return

    if not module_installed("pip"):
        console.error("当前环境没有 pip，无法卸载依赖")
        raise SystemExit(1)

    returncode = _run_pip(cmd, f"卸载 {extra}", [
        f"当前环境: {sys.executable}",
        f"将要卸载: {' '.join(installed)}",
        f"执行命令: {' '.join(cmd)}",
    ])
    if returncode != 0:
        console.error(f"卸载失败，pip 退出码 {returncode}")
        raise SystemExit(returncode)
    console.success("卸载完成。")


demo = CanvasCommand(
    "demo",
    context_settings=demos.context_settings,
    callback=demos.callback,
    params=list(demos.params),
    help=demos.help,
    epilog=demos.epilog,
)
