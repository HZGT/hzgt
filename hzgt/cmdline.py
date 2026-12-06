"""hzgt 命令行入口。

提供 ``ftps``（FTP 服务）、``fs``（文件服务）、``docs``（本地文档服务）、
``ips``（网卡地址）、``demos``（示例程序）与 ``install``（安装可选依赖）等子命令。
``__losf`` 是 click group 入口名，``setup.py`` 的 console_scripts 依赖该名称。
"""

import importlib.metadata
import importlib.util
import os
import platform
import re
import shutil
import subprocess
import sys
import threading
import time
import webbrowser
from pathlib import Path

import click
import click.formatting

try:
    from click._compat import term_len
    from click._textwrap import TextWrapper
except ImportError:  # click < 8 不提供这些内部模块
    term_len = None
    TextWrapper = None

from .__version import __version__ as hzgt_version
from .__version._extras import EXTRAS
from .tools import Ftpserver, file_server
from .core.ipss import getip
from .core._internal.constants import CURRENT_USERNAME
from ._cli.console import console
from ._cli.config import (
    CONFIG_DIR,
    CONFIG_FILE,
    KEYS,
    LOG_DIR,
    ensure_dirs,
    flat_items,
    get_value,
    load_config,
    reset_all,
    reset_value,
    resolve_pip_index,
    set_value,
)
from ._cli.help import CanvasCommand, CanvasGroup
from ._cli.live import LiveDashboard
from ._cli.repl import _ignore_sigint, run_repl
from ._cli.traceback import format_exception
from ._cli.formatting import _resolve_res, _format_output

__HELP_CTRL_SET_DICT = {'help_option_names': ['-h', '--help']}  # 让 -h 与 --help 功能一样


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
      hzgt ftps [目录]            启动 FTP 服务
      hzgt demos                  运行示例程序（hzgt demo <编号> 快速运行）
      hzgt install <extra>        安装可选依赖（mysql / pg / pg2 / mqtt / ftp / all）
      hzgt upgrade                把 hzgt 自身升级到最新版本
      hzgt set/get/reset          读取或修改用户配置（默认包索引等）
      hzgt status                 查看运行环境与配置状态
      hzgt doctor                 检查环境是否正常
      hzgt logs [组件]            查看用户日志（fs / docs / ftps）
      hzgt clean                  清理日志与缓存

    \b
    直接运行 hzgt（不带参数）会进入交互式子环境，可直接输入上面的命令名。
    使用 hzgt <命令> -h 查看子命令的完整参数说明。
    """
    pass


# =-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=
# 服务统计辅助
# =-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=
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


# =-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=
# hzgt ftps
# =-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=
_FTP_PERMISSIONS = [
    ("e", "切换目录 (CWD)"),
    ("l", "列出文件 (LIST / NLST)"),
    ("r", "下载文件 (RETR)"),
    ("a", "追加写入 (APPE)"),
    ("d", "删除文件/目录 (DELE / RMD)"),
    ("f", "重命名 (RNFR / RNTO)"),
    ("m", "创建目录 (MKD)"),
    ("w", "上传文件 (STOR / STOU)"),
    ("M", "修改权限 (SITE CHMOD)"),
    ("T", "修改时间 (MFMT)"),
]
_FTP_PERM_CHARS = {item[0] for item in _FTP_PERMISSIONS}


def _prompt_ftp_user(default_dir: str, default_password: str, used_names: set[str]) -> dict:
    """逐步询问一个新 FTP 用户的目录、用户名、密码与权限。"""
    directory = os.path.abspath(os.path.expanduser(default_dir))
    while True:
        value = click.prompt("  共享目录", default=directory, show_default=True)
        # 先保留用户输入，校验失败时下次直接以它为默认值继续修改
        directory = os.path.abspath(os.path.expanduser(value))

        if os.path.isdir(directory):
            break

        # 目录不存在时不自动创建，必须由用户明确确认，避免输错路径后静默建空目录
        console.warn(f"目录不存在: {directory}")
        if click.confirm("  是否创建该目录？", default=False):
            try:
                os.makedirs(directory, exist_ok=True)
                if os.path.isdir(directory):
                    break
                raise OSError("创建后仍不是目录")
            except OSError as exc:
                console.error(f"目录不可用: {exc}；原输入已保留，请直接修改")

    username = ""
    while True:
        username = click.prompt("  用户名", default=username or "", show_default=False).strip()
        if not username:
            console.error("用户名不能为空")
            continue
        if username in used_names:
            console.error(f"用户名 {username} 已存在，请换一个")
            continue
        break

    password = click.prompt(
        "  密码", default=default_password, hide_input=True, show_default=False,
    )

    console.table(
        ["权限", "说明"], [list(item) for item in _FTP_PERMISSIONS],
        title="可用权限", section="ftps", column_styles=["perm", "value"],
    )
    perm = "elradfmwMT"
    while True:
        raw = click.prompt("  权限串", default=perm, show_default=True)
        invalid = [char for char in raw if char not in _FTP_PERM_CHARS]
        if invalid:
            bad = console.style("".join(dict.fromkeys(invalid)), "error")
            console.error(f"无效权限字符: {bad}；原输入已保留，请直接修改")
            perm = raw
            continue
        if not raw.strip():
            console.error("权限串不能为空")
            continue
        perm = raw
        break

    return {
        "directory": directory,
        "user": username,
        "password": password,
        "perm": perm,
    }


def _ftps_user_wizard(default_dir: str, default_password: str,
                      used_names: set[str] | None = None) -> list[dict]:
    """交互式添加多个用户；非 TTY 下直接报错。"""
    if not sys.stdin.isatty():
        console.error("-au/--add-user 需要在交互式终端中运行")
        raise SystemExit(2)

    console.panel("添加 FTP 用户", [
        "按提示逐步填写，直接回车使用默认值。",
        "权限字符输错会保留原输入，直接修改即可。",
    ])
    users: list[dict] = []
    used: set[str] = set(used_names or ())
    while True:
        console.write(console.style(f"第 {len(users) + 1} 个用户", "prompt"))
        item = _prompt_ftp_user(default_dir, default_password, used)
        users.append(item)
        used.add(item["user"])
        if not click.confirm("继续添加用户？", default=False):
            break
    return users
@click.command(cls=CanvasCommand, context_settings=__HELP_CTRL_SET_DICT, epilog="")  # epilog 末尾额外信息
@click.argument('directory', default=lambda: os.getcwd(), type=click.STRING)
@click.option("-r", "--res", default=lambda: getip(-1, family="ipv4"), type=click.STRING,
              help="监听地址：可填 IP，或 hzgt ips 的索引（负数用 -- -1）", show_default="自动选择")
@click.option("-p", "--port", default=5001, type=click.INT, help="监听端口", show_default=True)
@click.option("-pe", "--perm", default="elradfmwMT", type=click.STRING, help="权限串，见下方说明",
              show_default=True)
@click.option("-u", "--user", default=CURRENT_USERNAME, type=click.STRING, help="登录用户名",
              show_default=True)
@click.option("-pw", "--password", default=CURRENT_USERNAME, type=click.STRING, help="登录密码",
              show_default=True)
@click.option("-rl", "--read-limit", default=20, type=click.INT, help="读取限速（MB/s）",
              show_default=True)
@click.option("-wl", "--write-limit", default=20, type=click.INT, help="写入限速（MB/s）",
              show_default=True)
@click.option("-au", "--add-user", "add_user", is_flag=True, default=False,
              help="交互式添加额外用户（目录/用户名/密码/权限）")
def ftps(directory, res, port, perm, user, password, read_limit, write_limit, add_user):
    """启动 FTP 服务端。

    \b
    示例:
      hzgt ftps ./share                       # 当前目录，端口 5001
      hzgt ftps ./share -p 2121 -u demo -pw demo
      hzgt ftps ./share -r 0                  # 绑定 hzgt ips 的第 0 个地址
      hzgt ftps ./share -au                   # 交互式追加用户

    \b
    启动后画布会显示登录命令：open <监听地址> <端口>，可直接在 FTP 客户端执行。
    用 -au/--add-user 可按提示逐步添加额外用户（目录/用户名/密码/权限）。

    \b
    权限串 perm 的每一位:
      e  切换目录    l  列出文件    r  下载
      a  追加写入    d  删除        f  重命名
      m  创建目录    w  上传        M  修改权限
      T  修改时间

    默认用户名/密码为当前计算机用户名，仅建议在内网临时使用。
    """
    users = [{
        "directory": directory,
        "user": user,
        "password": password,
        "perm": perm,
    }]
    if add_user:
        users.extend(_ftps_user_wizard(directory, password, {user}))

    login = f"open {res} {port}"
    live = LiveDashboard("HZGT FTP 服务")
    started = time.monotonic()
    interrupted = False
    try:
        with live:
            status = [f"监听地址: {res}:{port}"]
            for item in users:
                status.append(
                    f"用户: {item['user']} -> {item['directory']} ({item['perm']})"
                )
            live.set_status(status)
            live.set_urls([f"ftp://{res}:{port}"])
            live.set_notes("FTP 常用命令", [
                login,
                f"user {users[0]['user']} {users[0]['password']}",
                "ls",
                "get <远程文件>",
                "put <本地文件>",
                "bye",
            ])
            live.set_stats_provider(lambda: [
                f"运行: {_elapsed_text(started)}    用户: {len(users)}    "
                f"读限速: {read_limit}MB/s    写限速: {write_limit}MB/s"
            ])
            server = Ftpserver(logger=live.logger("hzgt.cli.ftps"))
            for item in users:
                server.add_user(
                    item["directory"], item["user"], item["password"], perm=item["perm"]
                )
            server.start(res, port, read_limit=read_limit * 1024,
                         write_limit=write_limit * 1024)
    except KeyboardInterrupt:
        interrupted = True
        console.write()
        console.warn("正在退出 HZGT FTP 服务 ...")
    except OSError as exc:
        console.error(f"无法启动 FTP 服务（端口 {port} 可能被占用）: {exc}")
        raise SystemExit(1)
    if interrupted:
        console.success("HZGT FTP 服务已退出。")


# =-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=
# hzgt fs
# =-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=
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


# =-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=
# hzgt docs
# =-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=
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
    docs_dir = Path(__file__).resolve().parent / "docs" / "site"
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


# =-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=
# hzgt ips
# =-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=
def _join_addrs(items) -> str:
    """把接口的地址列表拼成多行文本，供表格单元展示。"""
    return "\n".join(item["address"] for item in items) if items else "-"


def _render_ips_simple(result) -> None:
    """简单模式：带序号的面板 + 地址总数。"""
    if isinstance(result, str):
        values = [result]
    else:
        values = [str(item) for item in (result or [])]
    if not values:
        console.warn("没有找到匹配的网络地址")
        return

    lines = [
        f" {console.style('[' + str(i) + ']', 'index', 'ips')} {addr}"
        for i, addr in enumerate(values)
    ]
    lines += ["", console.style(f"共 {len(values)} 个地址", "summary", "ips")]
    console.panel("网卡地址", lines, raw=True)


def _render_ips_details(result, table: bool) -> None:
    """详情模式：表格或分块细节 + 汇总统计。"""
    interfaces = result if isinstance(result, list) else [result]
    if not interfaces:
        console.warn("没有找到匹配的网络接口")
        return

    ipv4 = sum(len(item.get("ipv4") or []) for item in interfaces)
    ipv6 = sum(len(item.get("ipv6") or []) for item in interfaces)
    mac = sum(len(item.get("mac") or []) for item in interfaces)
    summary = f"接口 {len(interfaces)} · IPv4 {ipv4} · IPv6 {ipv6} · MAC {mac}"

    if table:
        rows = [
            [
                str(i),
                item["name"],
                _join_addrs(item.get("ipv4")),
                _join_addrs(item.get("ipv6")),
                _join_addrs(item.get("mac")),
            ]
            for i, item in enumerate(interfaces)
        ]
        console.table(
            ["#", "接口", "IPv4", "IPv6", "MAC"], rows,
            title="网卡详情", section="ips",
            column_styles=["index", "iface", "ipv4", "ipv6", "mac"],
        )
        console.write(console.style(summary, "summary", "ips"))
        return

    lines: list[str] = []
    for i, item in enumerate(interfaces):
        if i:
            lines.append("")
        lines.append(console.style(f"[{i}] {item['name']}", "iface", "ips"))
        for key in ("ipv4", "ipv6", "mac"):
            for addr in item.get(key) or []:
                lines.append(f"  {key:<4} " + console.style(addr["address"], key, "ips"))
    lines += ["", console.style(summary, "summary", "ips")]
    console.panel("网卡详情", lines, raw=True)
@click.command(cls=CanvasCommand, context_settings=__HELP_CTRL_SET_DICT, epilog="")
@click.argument('index', nargs=1, type=click.INT, required=False, default=None)
@click.option('-d', '--details', is_flag=True, default=False,
              help='显示详细信息（接口名称、地址类型等）')
@click.option('-f', '--family', type=click.Choice(['ipv4', 'ipv6', 'mac', 'all']),
              default='all', help='筛选地址类型: ipv4, ipv6, mac 或 all')
@click.option('--no-mac', is_flag=True, default=False,
              help='不显示mac地址（当family=all时有效）')
@click.option('-t', '--table', is_flag=True, default=False,
              help='以表格形式显示详细信息（自动启用--details）')
@click.option('-j', '--j', is_flag=True, default=False,
              help='以JSON格式输出（适合程序处理）')
def ips(index, details, family, no_mac, table, j):
    """
    获取本机网络接口信息

    如果索引 index 为负数，请使用: hzgt ips -- -1

    ⚠️ 重要提示：

      选项（如 -j, -d, -t 等）必须放在 -- 之前

      正确：hzgt ips -j -- -1

      错误：hzgt ips -- -1 -j

    示例:

      # 1. 基础用法

      hzgt ips                  # 所有IP地址

      hzgt ips 0                # 第一个IP地址

      hzgt ips -- -1            # 最后一个IP地址（负数索引）

      # 2. 筛选功能

      hzgt ips -f ipv4          # 只显示ipv4地址

      hzgt ips -f ipv6          # 只显示ipv6地址

      hzgt ips -f mac           # 只显示mac地址

      hzgt ips -f ipv4 --no-mac # ipv4地址，不显示mac

      # 3. 显示模式

      hzgt ips -d               # 详细信息（默认格式）

      hzgt ips -t               # 表格形式（更清晰）

      hzgt ips -j               # JSON格式（程序友好）

      # 4. 混合模式

      hzgt ips -j -f ipv4 -- -1 # 以json格式显示最后一个IP地址信息(仅ipv4)
    """
    # 处理参数逻辑
    if table:
        details = True  # 表格模式自动启用详细信息

    # click 已限定取值，all 表示不过滤
    family_param = None if family == 'all' else family

    # 调用 getip（始终不过滤环回和链路本地地址）
    result = getip(
        index=index,
        details=details or j,  # JSON输出也需要详细信息
        family=family_param,
        include_mac=not no_mac,
        ignore_loopback=False,  # 固定不过滤
        ignore_link_local=False  # 固定不过滤
    )

    # 非 TTY / JSON 保持纯文本，方便管道与程序处理
    if j or not console.is_tty:
        console.write(_format_output(result, details, table, j, index))
        return

    if details or table:
        _render_ips_details(result, table)
    else:
        _render_ips_simple(result)


# =-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=
# =-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=
# hzgt demos
# =-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=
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
    from .demos import available_demos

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
    module = import_module(f".demos.{name}", __package__)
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
    默认包索引按 命令行 -i > HZGT_INDEX_URL > 配置 pip.url > 清华源 解析。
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


# =-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=
# hzgt upgrade
# =-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=
def _version_tuple(text) -> tuple:
    """把版本号拆成可比较的整数元组，忽略前缀与分隔符差异。"""
    return tuple(int(part) for part in re.findall(r"\d+", str(text)))


def _is_prerelease(version: str) -> bool:
    """判断版本号是否为预发布版（a/b/rc/dev 等）。"""
    return bool(re.search(r"(?:a|b|rc|alpha|beta|pre|preview|dev)\d*$", str(version), re.IGNORECASE))


def _latest_version(index: str, *, allow_pre: bool = False, timeout: float = 8.0) -> str:
    """从安装所用的包索引（PEP 503 Simple）查询 hzgt 最新版本。"""
    import requests

    url = index.rstrip("/") + "/hzgt/"
    response = requests.get(url, timeout=timeout)
    response.raise_for_status()
    versions = set(re.findall(r"hzgt-([0-9][^-]*?)(?:-py[0-9]|\.tar\.gz|\.zip)", response.text))
    if not versions:
        raise ValueError(f"索引中未找到 hzgt: {url}")
    if not allow_pre:
        stable = {version for version in versions if not _is_prerelease(version)}
        if stable:
            versions = stable
    return max(versions, key=_version_tuple)


def _installed_version():
    """返回 pip 安装记录中的版本；源码运行时返回 ``None``。"""
    try:
        return importlib.metadata.version("hzgt")
    except importlib.metadata.PackageNotFoundError:
        return None


@click.command(cls=CanvasCommand, context_settings=__HELP_CTRL_SET_DICT, epilog="")
@click.option('-c', '--check', is_flag=True, help='只检查最新版本，不执行安装')
@click.option('-dr', '--dry-run', is_flag=True, help='只显示将执行的 pip 命令')
@click.option('-i', '--index-url', default=None, type=click.STRING,
              help='覆盖包索引（默认读取 pip.url 配置）')
@click.option('--pre/--no-pre', 'pre', default=None,
              help='是否允许预发布版本（默认读取 upgrade.pre 配置）')
def upgrade(check, dry_run, index_url, pre):
    """把 hzgt 自身升级到最新版本。

    \b
    hzgt upgrade                检查并直接升级
    hzgt upgrade -c             只检查是否有新版本
    hzgt upgrade -dr            只打印将执行的 pip 命令
    hzgt upgrade -i https://pypi.org/simple

    \b
    默认包索引来自配置项 pip.url（默认清华源），可用以下命令修改：
      hzgt set pip.url https://pypi.tuna.tsinghua.edu.cn/simple
    """
    index = resolve_pip_index(index_url)
    current = hzgt_version
    installed = _installed_version()
    use_pre = bool(load_config()["upgrade"]["pre"]) if pre is None else pre

    console.panel("hzgt 升级", [
        f"当前版本: {current}",
        f"安装记录: {installed or '未检测到（可能以源码方式运行）'}",
        f"包索引:   {index}",
    ])

    latest = None
    try:
        latest = _latest_version(index, allow_pre=use_pre)
    except Exception as exc:
        if check:
            console.error(f"无法获取最新版本: {exc}")
            raise SystemExit(1)
        console.warn(f"无法获取最新版本: {exc}，仍将尝试升级")

    if latest:
        console.write(f"最新版本: {latest}")
        if _version_tuple(latest) <= _version_tuple(current):
            console.success("当前已是最新版本。")
            return

    if check:
        console.warn(f"有新版本可用: {latest}")
        console.info("执行 hzgt upgrade 即可升级。")
        return

    if installed is None:
        console.warn("未检测到 pip 安装记录，升级可能不会更新当前源码。")

    cmd = [sys.executable, "-m", "pip", "install", "-U", "hzgt", "-i", index]
    if use_pre:
        cmd.append("--pre")

    if dry_run:
        console.info("执行命令: " + " ".join(cmd))
        return

    if importlib.util.find_spec("pip") is None:
        console.error("当前环境没有 pip，无法升级")
        raise SystemExit(1)

    live = LiveDashboard("升级 hzgt")
    with live:
        live.set_status([
            f"当前版本: {current}",
            f"目标版本: {latest or '最新版'}",
            f"包索引:   {index}",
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
        console.error(f"升级失败，pip 退出码 {returncode}")
        raise SystemExit(returncode)
    console.success("升级完成，重新打开终端后生效。")


# =-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=
# hzgt set / get / reset
# =-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=
def _unknown_key(key: str):
    console.error(f"未知配置项: {key}")
    console.write("可用配置项:")
    for name, (_, description) in KEYS.items():
        console.write(f"  {name:<14} {description}")
    raise SystemExit(2)


@click.command(name="set", cls=CanvasCommand, context_settings=__HELP_CTRL_SET_DICT, epilog="")
@click.argument("key")
@click.argument("value")
def set_cmd(key, value):
    """设置用户配置（保存到 ~/.hzgt/config.ini）。

    \b
    示例:
      hzgt set pip.url https://pypi.tuna.tsinghua.edu.cn/simple
      hzgt set pip.url https://pypi.org/simple
      hzgt set cli.max_logs 12
      hzgt set upgrade.pre true
    """
    if key not in KEYS:
        _unknown_key(key)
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
    hzgt get pip.url      只读取默认包索引
    """
    def _fmt(value) -> str:
        return str(value).lower() if isinstance(value, bool) else str(value)

    def _describe(name: str, value, fallback) -> list[str]:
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
    hzgt reset            恢复全部默认配置
    hzgt reset pip.url    只恢复默认包索引（清华源）
    hzgt reset -y         跳过确认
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
        console.success(f"{key} 已恢复默认值: {value}")
        return

    reset_all()
    console.success(f"已恢复全部默认配置（{CONFIG_FILE} 已删除）")


# =-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=
# hzgt status / doctor / logs
# =-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=
_OPTIONAL_MODULES = {
    "mysql": "pymysql",
    "pg": "psycopg",
    "pg2": "psycopg2",
    "mqtt": "paho",
    "ftp": "pyftpdlib",
}


def _module_installed(module: str) -> bool:
    try:
        return importlib.util.find_spec(module) is not None
    except (ImportError, ValueError):
        return False


@click.command(cls=CanvasCommand, context_settings=__HELP_CTRL_SET_DICT, epilog="")
def status():
    """查看 hzgt 运行环境、配置与可选依赖状态。"""
    def _label(text: str) -> str:
        return console.style(text, "label", "status")

    def _path(value) -> str:
        return console.style(str(value), "path", "status")

    lines = [
        f"{_label('版本:')}     {hzgt_version}",
        f"{_label('Python:')}   {platform.python_version()}  ({_path(sys.executable)})",
        f"{_label('平台:')}     {platform.system()} {platform.release()}",
        f"{_label('工作目录:')} {_path(os.getcwd())}",
        f"{_label('配置:')}     {_path(CONFIG_FILE)} "
        f"({'已创建' if CONFIG_FILE.is_file() else '默认，尚未创建'})",
        f"{_label('日志目录:')} {_path(LOG_DIR)}",
        f"{_label('终端:')}     {'TTY' if console.is_tty else '非 TTY（纯文本模式）'}",
        "",
        _label("可选依赖:"),
    ]
    for extra, module in _OPTIONAL_MODULES.items():
        state = "已安装" if _module_installed(module) else "未安装"
        lines.append(f"  {extra:<6} {state}")
    console.panel("HZGT 状态", lines, raw=True)


@click.command(cls=CanvasCommand, context_settings=__HELP_CTRL_SET_DICT, epilog="")
def doctor():
    """检查 hzgt 的运行环境是否正常。"""
    checks: list[tuple[str, bool, str, bool]] = []

    checks.append(("Python >= 3.8", sys.version_info >= (3, 8), platform.python_version(), True))

    try:
        ensure_dirs()
        writable = os.access(CONFIG_FILE.parent, os.W_OK)
        detail = str(CONFIG_FILE.parent)
    except Exception as exc:
        writable = False
        detail = f"{CONFIG_FILE.parent}: {exc}"
    checks.append(("用户目录", writable, detail, True))

    site = Path(__file__).resolve().parent / "docs" / "site" / "index.html"
    checks.append(("文档站点", site.is_file(), str(site), True))
    checks.append(("pip", importlib.util.find_spec("pip") is not None, "python -m pip", True))
    checks.append(("python-multipart", _module_installed("python_multipart"), "文件上传解析", True))
    checks.append(("psutil", _module_installed("psutil"), "网卡信息", True))

    for extra, module in _OPTIONAL_MODULES.items():
        checks.append((f"可选 {extra}", _module_installed(module), module, False))

    index = resolve_pip_index()
    try:
        import requests

        # 部分镜像（如清华源）会拒绝没有 User-Agent 的请求并返回 403
        response = requests.get(
            index, headers={"User-Agent": "hzgt-doctor"}, timeout=4, stream=True
        )
        reachable = response.status_code < 400
        detail = f"{index} (HTTP {response.status_code})"
        response.close()
    except Exception as exc:
        reachable = False
        detail = f"{index} ({exc})"
    checks.append(("包索引", reachable, detail, True))

    lines = []
    for name, ok, detail, required in checks:
        if ok:
            marker = console.style("[ok]", "ok", "doctor")
        elif required:
            marker = console.style("[!!]", "warn", "doctor")
        else:
            marker = console.style("[--]", "skip", "doctor")
        label = console.style(f"{name:<18}", "label", "doctor")
        lines.append(f"{marker} {label} {detail}")

    failed = sum(1 for _, ok, _, required in checks if required and not ok)
    missing_optional = sum(1 for _, ok, _, required in checks if not required and not ok)
    lines += [
        "",
        f"共 {len(checks)} 项检查：必需项异常 {failed} 项，可选依赖未安装 {missing_optional} 个",
    ]
    console.panel("HZGT 环境检查", lines, raw=True)


def _human_size(size: int) -> str:
    value = float(size)
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024 or unit == "GB":
            return f"{int(value)}B" if unit == "B" else f"{value:.1f}{unit}"
        value /= 1024
    return f"{value:.1f}GB"


_LOG_COMPONENTS = ["fs", "docs", "ftps", "fileserver"]


def _tail_lines(path: Path, count: int) -> list[str]:
    """从文件末尾按块读取最后 ``count`` 行，避免把大日志整体载入内存。"""
    count = max(1, int(count))
    with path.open("rb") as handle:
        handle.seek(0, os.SEEK_END)
        position = handle.tell()
        block = 4096
        chunks: list[bytes] = []
        newlines = 0
        # 多读一行作为边界，保证截取的位置落在完整行上
        while position > 0 and newlines <= count:
            size = min(block, position)
            position -= size
            handle.seek(position)
            chunk = handle.read(size)
            chunks.append(chunk)
            newlines += chunk.count(b"\n")
            block = min(block * 2, 1 << 20)
    data = b"".join(reversed(chunks)).decode("utf-8", errors="replace")
    return data.splitlines()[-count:]


def _show_log_tail(path: Path, count: int) -> None:
    """显示日志文件最后 ``count`` 行。"""
    try:
        tail = _tail_lines(path, count)
    except OSError as exc:
        console.error(f"读取日志失败: {exc}")
        raise SystemExit(1)
    # 不截断日志行：面板按终端宽度自动换行，保证最后 N 行内容完整可读
    console.panel(f"日志 · {path.name}", tail or ["（空）"], raw=False)
    console.write(console.style(f"文件: {path}", "file", "logs"))


@click.command(cls=CanvasCommand, context_settings=__HELP_CTRL_SET_DICT, epilog="")
@click.argument("name", required=False,
                type=click.Choice(_LOG_COMPONENTS, case_sensitive=False))
@click.option("-n", "--lines", default=None, type=click.IntRange(min=1),
              help="显示最后 N 行；组件日志默认取 logs.lines（初始 20）")
def logs(name, lines):
    """查看用户日志（默认位于 ~/.hzgt/logs）。

    \b
    hzgt logs                列出全部日志文件
    hzgt logs -n 30          查看最新日志的最后 30 行
    hzgt logs fs             查看 fs 日志的最后 20 行
    hzgt logs fs -n 30       查看 fs 日志的最后 30 行
    hzgt logs docs           查看 docs 日志
    hzgt logs ftps           查看 ftps 日志

    \b
    不写 -n 时，组件日志的默认行数读取配置项 logs.lines：
      hzgt get logs.lines
      hzgt set logs.lines 50
    """
    ensure_dirs()
    default_lines = max(1, int(load_config()["logs"]["lines"]))

    if name:
        component = name.lower()
        path = LOG_DIR / component / f"{component}.log"
        if not path.is_file():
            console.warn(f"暂无 {component} 日志: {path}")
            return
        _show_log_tail(path, lines if lines is not None else default_lines)
        return

    if lines is not None:
        candidates = (
            sorted(LOG_DIR.rglob("*.log"), key=lambda p: p.stat().st_mtime, reverse=True)
            if LOG_DIR.is_dir() else []
        )
        if not candidates:
            console.warn("暂无日志文件")
            return
        _show_log_tail(candidates[0], lines)
        return

    if not LOG_DIR.is_dir():
        console.info("暂无日志目录")
        console.write(console.style(f"日志目录: {LOG_DIR}", "file", "logs"))
        return
    files = sorted(LOG_DIR.rglob("*.log"))
    if not files:
        console.info("暂无日志文件")
        console.write(console.style(f"日志目录: {LOG_DIR}", "file", "logs"))
        return
    rows = [[p.relative_to(LOG_DIR).as_posix(), _human_size(p.stat().st_size)] for p in files]
    console.table(
        ["文件", "大小"], rows,
        title=f"日志目录 · {LOG_DIR}", section="logs",
        column_styles=["path", "size"],
    )


@click.command(cls=CanvasCommand, context_settings=__HELP_CTRL_SET_DICT, epilog="")
@click.option('-l', '--logs', 'clean_logs', is_flag=True, help='只清理日志')
@click.option('-c', '--cache', 'clean_cache', is_flag=True, help='只清理缓存')
@click.option('-y', '--yes', is_flag=True, help='跳过确认')
@click.option('-n', '--dry-run', is_flag=True, help='只显示将删除的文件')
def clean(clean_logs, clean_cache, yes, dry_run):
    """清理 hzgt 日志与缓存（默认两者都清理）。

    \b
    hzgt clean              清理日志和缓存（会先确认）
    hzgt clean -l           只清理日志
    hzgt clean -c           只清理缓存
    hzgt clean -n           只查看将删除的内容
    hzgt clean -y           跳过确认
    """
    ensure_dirs()
    targets: list[Path] = []
    both = not (clean_logs or clean_cache)
    if clean_logs or both:
        targets.append(LOG_DIR)
    if clean_cache or both:
        targets.append(CONFIG_DIR / "cache")

    files = [
        path for target in targets if target.is_dir()
        for path in target.rglob("*") if path.is_file()
    ]
    if not files:
        console.info("没有需要清理的文件")
        return

    rows = [[path.as_posix(), _human_size(path.stat().st_size)] for path in files]
    total = sum(path.stat().st_size for path in files)
    console.table(
        ["文件", "大小"], rows,
        title=f"待清理 · 共 {len(files)} 个文件 / {_human_size(total)}",
        section="logs", column_styles=["path", "size"],
    )

    if dry_run:
        console.info("dry-run：未删除任何文件")
        return

    if not yes:
        if not console.is_tty:
            console.error("非交互环境请加 -y 确认清理")
            raise SystemExit(1)
        click.confirm("确认删除以上文件？", abort=True)

    errors: list[str] = []
    for target in targets:
        if not target.exists():
            continue
        try:
            if target.is_dir():
                shutil.rmtree(target)
            else:
                target.unlink()
        except OSError as exc:
            errors.append(f"{target}: {exc}")
    ensure_dirs()

    remaining = [path for path in files if path.exists()]
    deleted = len(files) - len(remaining)
    try:
        deleted_size = total - sum(path.stat().st_size for path in remaining)
    except OSError:
        deleted_size = total

    if deleted:
        console.success(f"已清理 {deleted} 个文件（{_human_size(deleted_size)}）")
    for message in errors:
        console.error(f"删除失败: {message}")
    if remaining:
        console.warn(f"仍有 {len(remaining)} 个文件未删除（可能被占用）")


demo = CanvasCommand(
    "demo",
    context_settings=demos.context_settings,
    callback=demos.callback,
    params=list(demos.params),
    help=demos.help,
    epilog=demos.epilog,
)

__losf.add_command(ftps)
__losf.add_command(fs)
__losf.add_command(docs)
__losf.add_command(ips)
__losf.add_command(demos)
__losf.add_command(demo)
__losf.add_command(install)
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
    except BaseException as exc:
        console.write(
            format_exception(exc, project_roots=[str(Path(__file__).resolve().parent)]),
            err=True,
        )
        raise SystemExit(1)


if __name__ == "__main__":
    main()
