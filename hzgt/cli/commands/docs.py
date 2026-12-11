"""hzgt docs 命令：本地文档服务。"""

import threading
import time
import webbrowser
from pathlib import Path

import click

from ...net.fileserver import file_server
from ..base import __HELP_CTRL_SET_DICT, _close_server, _server_stats
from ..ui.console import console
from ..ui.formatting import _resolve_res
from ..ui.help import CanvasCommand
from ..ui.live import LiveDashboard


@click.command(cls=CanvasCommand, context_settings=__HELP_CTRL_SET_DICT, epilog="")
@click.option("-r", "--res", default="0.0.0.0", type=click.STRING,
              help="监听地址：可填 IP，或 hzgt ips 的索引（负数用 -- -3）", show_default="自动选择")
@click.option("-p", "--port", default=9091, type=click.INT, help="监听端口", show_default=True)
@click.option("--open/--no-open", "open_browser", default=True,
              help="启动后自动用浏览器打开文档首页")
def docs(res, port, open_browser):
    """启动 hzgt 本地文档服务器（服务已生成的 HTML 站点）。

    \b
    示例:
      hzgt docs                 # 端口 9091，并自动打开 index.html
      hzgt docs -p 8000
      hzgt docs --no-open
      hzgt docs -r 0            # 绑定 hzgt ips 的第 0 个地址

    直接服务包内自带的 hzgt/docs/site，不扫描其它路径。
    """
    docs_dir = Path(__file__).resolve().parents[2] / "docs" / "site"
    if not (docs_dir / "index.html").is_file():
        console.error("未找到包内文档：hzgt/docs/site/index.html。")
        console.error("请先执行 build.bat 同步 docs 后再试。")
        raise SystemExit(1)

    res = _resolve_res(res)
    live = LiveDashboard("HZGT 文档服务")
    started = time.monotonic()
    httpserver = None
    serving = False
    interrupted = False
    try:
        with live:
            live.set_status([
                f"文档目录: {docs_dir}",
                f"监听地址: {res}:{port}",
                "Ctrl+C 退出",
            ])
            httpserver, server_urls = file_server(
                str(docs_dir), res, port, bool_run=False, inline=True,
                logger=live.logger("hzgt.cli.docs"),
            )
            page_urls = [url.rstrip("/") + "/index.html" for url in server_urls]
            live.set_urls(page_urls or ["未找到可用地址"])
            live.set_stats_provider(lambda: _server_stats(httpserver, started))
            if open_browser and page_urls:
                threading.Timer(0.5, webbrowser.open, args=(page_urls[0],)).start()
            serving = True
            httpserver.serve_forever()
    except KeyboardInterrupt:
        interrupted = True
        console.write()
        console.warn("正在退出 HZGT 文档服务 ...")
    except OSError as exc:
        console.error(f"无法启动文档服务器（端口 {port} 可能被占用）: {exc}")
        raise SystemExit(1)
    finally:
        _close_server(httpserver, started=serving)
    if interrupted:
        console.success("HZGT 文档服务已退出。")
