"""HZGT 命令行入口：注册子命令并处理 REPL / 异常。

子命令实现位于 :mod:`hzgt.cli.commands`，终端 UI 位于 :mod:`hzgt.cli.ui`。
``__losf`` 是 click group 入口名，``setup.py`` 的 console_scripts 依赖该名称。
"""

import os
import sys
from pathlib import Path

import click

from ..__version import __version__ as hzgt_version
from .base import ExitSubshell, __HELP_CTRL_SET_DICT
from .upgrade import report_background_upgrade
from .commands.config import get_cmd, reset_cmd, set_cmd
from .ui.console import console
from .commands.docs import docs
from .commands.ftp import ftps
from .commands.fs import fs
from .ui.help import CanvasGroup
from .commands.inspect import clean, doctor, logs, status
from .commands.ips import ips
from .repl import _ignore_sigint, run_repl
from .commands.tools import delete, demo, demos, install
from .ui.traceback import format_exception
from .commands.upgrade import upgrade


# =-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=
# group
# hzgt -v
# =-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=
def print_version(ctx, param, value):
    """版本选项的回调函数"""
    if not value or ctx.resilient_parsing:
        return
    console.write(f"当前版本: {hzgt_version}")
    ctx.exit()  # 显示版本后退出


@click.group(cls=CanvasGroup, context_settings=__HELP_CTRL_SET_DICT)
@click.option('-v', '--version',
              is_flag=True,
              callback=print_version,
              expose_value=False,
              is_eager=True,  # 确保优先处理
              help='显示版本信息')
def __losf():
    """HZGT 工具箱。

    \b
    常用命令:
      hzgt ips                    查看本机网络接口地址
      hzgt fs [目录]              启动静态文件服务
      hzgt docs                   启动本地文档服务器
      hzgt ftps start|-au         启动 FTP 服务 / 添加用户
      hzgt demos                  运行示例程序（hzgt demo <编号> 快速运行）
      hzgt install <extra>        安装可选依赖（mysql / pg / pg2 / mqtt / ftp / all）
      hzgt del <extra>            卸载可选依赖
      hzgt upgrade                把 hzgt 自身升级到最新版本
      hzgt set/get/reset          读取或修改用户配置（默认包索引等）
      hzgt status                 查看运行环境与配置状态
      hzgt doctor                 检查环境是否正常
      hzgt logs [组件]            查看用户日志（fs / docs / ftps / upgrade）
      hzgt clean                  清理日志与缓存

    \b
    直接运行 hzgt（不带参数）会进入交互式子环境，可直接输入上面的命令名。
    使用 hzgt <命令> -h 查看子命令的完整参数说明。
    """
    pass


__losf.add_command(ftps)
__losf.add_command(fs)
__losf.add_command(docs)
__losf.add_command(ips)
__losf.add_command(demos)
__losf.add_command(demo)
__losf.add_command(install)
__losf.add_command(delete)
__losf.add_command(upgrade)
__losf.add_command(set_cmd)
__losf.add_command(get_cmd)
__losf.add_command(reset_cmd)
__losf.add_command(status)
__losf.add_command(doctor)
__losf.add_command(logs)
__losf.add_command(clean)


def main() -> None:
    """click 入口包装：裸命令进入子环境，其余统一帮助、版本、取消和异常输出。"""
    report_background_upgrade()
    if len(sys.argv) == 1:
        if sys.stdout.isatty() and not os.environ.get("HZGT_NO_REPL"):
            try:
                run_repl(__losf, hzgt_version)
            except KeyboardInterrupt:
                _ignore_sigint()
                console.write()
                console.success("已退出 HZGT 子环境。")
            return
        console.help(__losf.get_help(click.Context(__losf, info_name="hzgt")), "hzgt")
        return

    try:
        __losf(standalone_mode=False)
    except click.exceptions.Exit as exc:
        raise SystemExit(exc.exit_code)
    except click.Abort:
        console.error("已取消")
        raise SystemExit(1)
    except click.ClickException as exc:
        if isinstance(exc, click.UsageError) and exc.ctx is not None:
            console.write(exc.ctx.get_usage())
        console.error(exc.format_message())
        raise SystemExit(exc.exit_code)
    except KeyboardInterrupt:
        _ignore_sigint()
        console.write()
        console.warn("已取消，程序退出。")
        raise SystemExit(130)
    except SystemExit:
        raise
    except ExitSubshell:
        raise SystemExit(0)
    except BaseException as exc:
        console.write(
            format_exception(exc, project_roots=[str(Path(__file__).resolve().parent.parent)]),
            err=True,
        )
        raise SystemExit(1)


if __name__ == "__main__":
    main()
