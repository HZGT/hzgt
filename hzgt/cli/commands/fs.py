"""hzgt fs 命令：静态文件服务。"""

import os
import time

import click

from ...net.fileserver import file_server
from ..base import __HELP_CTRL_SET_DICT, _close_server, _server_stats
from ..ui.console import console
from ..ui.formatting import _resolve_res
from ..ui.help import CanvasCommand
from ..ui.live import LiveDashboard


@click.command(cls=CanvasCommand, context_settings=__HELP_CTRL_SET_DICT, epilog="")
@click.argument('directory', default=lambda: os.getcwd(), type=click.STRING, required=False)
@click.option("-r", "--res", default="0.0.0.0", type=click.STRING,
              help="监听地址：可填 IP，或 hzgt ips 的索引（负数用 -- -3）", show_default="自动选择")
@click.option("-p", "--port", default=9090, type=click.INT, help="监听端口", show_default=True)
def fs(directory, res, port):
    """启动静态文件服务器。

    \b
    示例:
      hzgt fs                        # 当前目录，端口 9090
      hzgt fs ./share -p 8000
      hzgt fs ./share -r 0           # 绑定 hzgt ips 的第 0 个地址

    启动后浏览器打开输出的 URL 即可浏览与下载，页面同时支持上传文件。
    """
    res = _resolve_res(res)
    live = LiveDashboard("HZGT 文件服务")
    started = time.monotonic()
    httpserver = None
    serving = False
    interrupted = False
    try:
        with live:
            live.set_status([
                f"共享目录: {directory}",
                f"监听地址: {res}:{port}",
                "浏览器打开下方地址即可访问，Ctrl+C 退出",
            ])
            httpserver, server_urls = file_server(
                directory, res, port, bool_run=False, logger=live.logger("hzgt.cli.fs")
            )
            live.set_urls(server_urls or ["未找到可用地址"])
            live.set_stats_provider(lambda: _server_stats(httpserver, started))
            serving = True
            httpserver.serve_forever()
    except KeyboardInterrupt:
        interrupted = True
        console.write()
        console.warn("正在退出 HZGT 文件服务 ...")
    except OSError as exc:
        console.error(f"无法启动文件服务（端口 {port} 可能被占用）: {exc}")
        raise SystemExit(1)
    finally:
        _close_server(httpserver, started=serving)
    if interrupted:
        console.success("HZGT 文件服务已退出。")
