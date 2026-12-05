"""hzgt 命令行入口。

提供 ``ftps``（FTP 服务）、``fs``（文件服务）、``docs``（本地文档服务）、
``ips``（网卡地址）、``demos``（示例程序）与 ``install``（安装可选依赖）等子命令。
``__losf`` 是 click group 入口名，``setup.py`` 的 console_scripts 依赖该名称。
"""

import importlib.util
import json
import os
import subprocess
import sys
import threading
import typing
import webbrowser
from pathlib import Path

import click
import click.formatting

# click 内部模块（click>=8 暴露），模块加载时一次性解析，不再函数内懒加载。
try:
    from click._compat import term_len
    from click._textwrap import TextWrapper
except ImportError:  # click < 8 不提供这些内部模块
    term_len = None
    TextWrapper = None

from .__version import __version__ as hzgt_version
from .__version._extras import EXTRAS
from .core import TerminalCanvas
from .tools import Ftpserver, file_server
from .core.ipss import getip
from .core.CONST import CURRENT_USERNAME


def __wrap_text(
        text: str,
        width: int = 78,
        initial_indent: str = "",
        subsequent_indent: str = "",
        preserve_paragraphs: bool = False,
) -> str:
    """A helper function that intelligently wraps text.  By default, it
    assumes that it operates on a single paragraph of text but if the
    `preserve_paragraphs` parameter is provided it will intelligently
    handle paragraphs (defined by two empty lines).

    If paragraphs are handled, a paragraph can be prefixed with an empty
    line containing the ``\\b`` character (``\\x08``) to indicate that
    no rewrapping should happen in that block.

    :param text: the text that should be rewrapped.
    :param width: the maximum width for the text.
    :param initial_indent: the initial indent that should be placed on the
                           first line as a string.
    :param subsequent_indent: the indent string that should be placed on
                              each consecutive line.
    :param preserve_paragraphs: if this flag is set then the wrapping will
                                intelligently handle paragraphs.
    """
    text = text.expandtabs()
    wrapper = TextWrapper(
        width,
        initial_indent=initial_indent,
        subsequent_indent=subsequent_indent,
        replace_whitespace=False,
    )
    if not preserve_paragraphs:
        return wrapper.fill(text)

    p: typing.List[typing.Tuple[int, bool, str]] = []
    buf: typing.List[str] = []
    indent = None

    def _flush_par() -> None:
        if not buf:
            return
        if buf[0].strip() == "\b":
            p.append((indent or 0, True, "\n".join(buf[1:])))
        else:
            p.append((indent or 0, False, " ".join(buf)))
        del buf[:]

    for line in text.splitlines():
        if not line:
            _flush_par()
            indent = None
        else:
            if indent is None:
                orig_len = term_len(line)
                line = line.lstrip()
                indent = orig_len - term_len(line)
            buf.append(line)
    _flush_par()

    rv = []
    for indent, raw, text in p:
        with wrapper.extra_indent(" " * indent):
            if raw:
                rv.append(wrapper.indent_only(text))
            else:
                rv.append(wrapper.fill(text))
    return "\n".join(rv)


def _patch_click_wrap_text() -> None:
    """仅为兼容的 click 版本替换 ``click.formatting.wrap_text``。

    - 只修改这一个属性，不影响 click 的其它行为；
    - 内部依赖 ``click._textwrap`` 的 TextWrapper，若版本不兼容则直接跳过。
    """
    if TextWrapper is None:
        return
    try:
        major = int(click.__version__.split('.')[0])
    except (ValueError, AttributeError):
        return
    if major < 8:
        return
    click.formatting.wrap_text = __wrap_text


_patch_click_wrap_text()

# ================================================== 重写 wrap_text 函数 =================================================

__HELP_CTRL_SET_DICT = {'help_option_names': ['-h', '--help']}  # 让 -h 与 --help 功能一样


# =-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=
# group
# hzgt -v
# =-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=
def print_version(ctx, param, value):
    """版本选项的回调函数"""
    if not value or ctx.resilient_parsing:
        return
    click.echo(f"当前版本: {hzgt_version}")
    ctx.exit()  # 显示版本后退出


def _resolve_res(res):
    """把 ``hzgt ips`` 的索引写法解析成实际 IP，其余值原样返回。"""
    tempips = getip()
    if isinstance(res, str) and res.lstrip('-').isdigit():
        index = int(res)
        if str(index) == res and -len(tempips) <= index < len(tempips):
            return tempips[index]
    return res


@click.group(context_settings=__HELP_CTRL_SET_DICT)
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
      hzgt demos                  运行示例程序
      hzgt install <extra>        安装可选依赖（mysql / pg / pg2 / mqtt / ftp / all）

    使用 hzgt <命令> -h 查看子命令的完整参数说明。
    """
    pass


# =-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=
# hzgt ftps
# =-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=
@click.command(context_settings=__HELP_CTRL_SET_DICT, epilog="")  # epilog 末尾额外信息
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
def ftps(directory, res, port, perm, user, password, read_limit, write_limit):
    """启动 FTP 服务端。

    \b
    示例:
      hzgt ftps ./share                       # 当前目录，端口 5001
      hzgt ftps ./share -p 2121 -u demo -pw demo
      hzgt ftps ./share -r 0                  # 绑定 hzgt ips 的第 0 个地址

    \b
    权限串 perm 的每一位:
      e  切换目录    l  列出文件    r  下载
      a  追加写入    d  删除        f  重命名
      m  创建目录    w  上传        M  修改权限
      T  修改时间

    默认用户名/密码为当前计算机用户名，仅建议在内网临时使用。
    """
    click.echo(f"工作目录: {directory}\n")
    fs = Ftpserver()
    fs.add_user(directory, user, password, perm=perm)
    fs.start(res, port, read_limit=read_limit * 1024, write_limit=write_limit * 1024)


# =-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=
# hzgt fs
# =-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=
@click.command(context_settings=__HELP_CTRL_SET_DICT, epilog="")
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
    httpserver, server_urls = file_server(directory, res, port, bool_run=False)  # 在当前目录创建服务器（不启动）
    for url in server_urls:
        click.echo(url)
    httpserver.serve_forever()


# =-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=
# hzgt docs
# =-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=
@click.command(context_settings=__HELP_CTRL_SET_DICT, epilog="")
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
        click.echo("未找到包内文档：hzgt/docs/site/index.html。", err=True)
        click.echo("请先执行 build.bat 同步 docs 后再试。", err=True)
        raise SystemExit(1)

    res = _resolve_res(res)
    try:
        httpserver, server_urls = file_server(str(docs_dir), res, port, bool_run=False, inline=True)
    except OSError as exc:
        raise click.ClickException(f"无法启动文档服务器: {exc}")

    click.echo(f"文档目录: {docs_dir}")
    for url in server_urls:
        click.echo(url)
    if open_browser and server_urls:
        page_url = server_urls[0].rstrip("/") + "/index.html"
        threading.Timer(0.5, webbrowser.open, args=(page_url,)).start()
    httpserver.serve_forever()


# =-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=
# hzgt ips
# =-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=
@click.command(context_settings=__HELP_CTRL_SET_DICT, epilog="")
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

    # 格式化输出
    output = _format_output(result, details, table, j, index)
    click.echo(output)


def _format_output(result, details, table, json_format, index=None):
    """格式化输出结果"""
    if json_format:
        return json.dumps(result, ensure_ascii=False, indent=2)

    if not details:
        # 简单IP列表输出
        if isinstance(result, list):
            if len(result) == 0:
                return "--"
            return "\n".join(str(ip) for ip in result)
        else:
            return str(result)

    # 详细信息输出
    if isinstance(result, dict):
        # 单个接口
        return _format_single_interface(result, table)
    elif isinstance(result, list) and result:
        # 接口列表
        return _format_interface_list(result, table, index)

    return "--"


def _format_single_interface(interface, table):
    """格式化单个接口信息"""
    if table:
        return _create_interface_table([interface])

    output = [f"Interface: {interface['name']}"]

    for key in ['ipv4', 'ipv6', 'mac']:
        if key in interface:
            addr_list = interface[key]
            if addr_list:
                output.append(f"  {key}:")
                for addr_info in addr_list:
                    # 从字典中提取 address 字段
                    output.append(f"    - {addr_info['address']}")

    return "\n".join(output)


def _format_interface_list(interfaces, table, index):
    """格式化接口列表"""
    if not interfaces:
        return "--"

    if table:
        return _create_interface_table(interfaces)

    output = []
    for i, interface in enumerate(interfaces):
        if index is None:
            output.append(f"[{i}] {interface['name']}")
        else:
            output.append(f"{interface['name']}")

        for key in ['ipv4', 'ipv6', 'mac']:
            if key in interface:
                addr_list = interface[key]
                if addr_list:
                    output.append(f"  {key}:")
                    for addr_info in addr_list:
                        output.append(f"    - {addr_info['address']}")

        if i < len(interfaces) - 1:
            output.append("─" * 40)

    return "\n".join(output)


def _format_value(addr_list):
    """格式化地址列表（用于表格显示）"""
    if not addr_list:
        return ''
    # 提取 address 字段并用换行拼接
    addresses = [item['address'] for item in addr_list]
    return '\n'.join(addresses)


def _display_width(text):
    """终端显示宽度（CJK 宽字符计 2，ANSI 转义计 0），复用 TerminalCanvas 的实现。"""
    return TerminalCanvas.display_width(text)


def _pad_cell(line, width):
    """将单行补空格到指定显示宽度（纯文本，不附加 ANSI 重置）。"""
    pad = width - _display_width(line)
    if pad > 0:
        return line + " " * pad
    return line


def _render_grid_table(headers, rows):
    """渲染纯文本 grid 表格，支持单元格内换行与 CJK 宽度对齐。

    不依赖 tabulate：列宽按各列最大显示宽度计算，多行单元格按行展开，
    保证 ``hzgt ips -t`` 在终端与重定向/管道（非 TTY）下都能得到可读输出。
    """
    cols = len(headers)
    rows = [[("" if c is None else str(c)) for c in row] for row in rows]

    # 每列宽度 = max(表头宽度, 该列所有单元格各行的显示宽度)
    widths = [_display_width(h) for h in headers]
    for row in rows:
        for ci, cell in enumerate(row):
            for sub in cell.split("\n"):
                w = _display_width(sub)
                if w > widths[ci]:
                    widths[ci] = w

    def _border(left, mid, right):
        return left + mid.join("─" * w for w in widths) + right

    def _render_row(cells):
        sub_lines = [c.split("\n") for c in cells]
        height = max((len(s) for s in sub_lines), default=1)
        out = []
        for r in range(height):
            parts = []
            for ci in range(cols):
                line = sub_lines[ci][r] if r < len(sub_lines[ci]) else ""
                parts.append(_pad_cell(line, widths[ci]))
            out.append("│" + "│".join(parts) + "│")
        return "\n".join(out)

    lines = [_border("┌", "┬", "┐")]
    lines.append(_render_row(headers))
    lines.append(_border("├", "┼", "┤"))
    for i, row in enumerate(rows):
        lines.append(_render_row(row))
        # 每个数据行之间加分隔线，最后一行后留给底边框
        if i < len(rows) - 1:
            lines.append(_border("├", "┼", "┤"))
    lines.append(_border("└", "┴", "┘"))
    return "\n".join(lines)


def _create_interface_table(interfaces):
    """创建纯文本 grid 表格输出（不依赖 tabulate）。"""
    headers = ["Interface Name", "ipv4", "ipv6", "mac"]
    rows = []
    for interface in interfaces:
        rows.append([
            interface['name'],
            _format_value(interface.get('ipv4')),
            _format_value(interface.get('ipv6')),
            _format_value(interface.get('mac')),
        ])
    return _render_grid_table(headers, rows)


# =-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=
# =-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=
# hzgt demos
# =-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=
@click.command(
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
    hzgt demos terminal             终端面板演示（Ctrl+C 退出）
    hzgt demos terminal --diagnose  只看终端环境诊断

    新增 demo 只需在 hzgt/demos/ 下添加模块并定义 run(argv)，无需注册。
    """
    from .demos import available_demos

    names = available_demos()
    if not name:
        click.echo("可用 demo：")
        for item in names:
            click.echo(f"  {item}")
        return

    if name not in names:
        raise click.ClickException(f"未知 demo: {name}；可用: {', '.join(names)}")

    from importlib import import_module
    module = import_module(f".demos.{name}", __package__)
    entry = getattr(module, "run", None)
    if not callable(entry):
        raise click.ClickException(f"demo {name!r} 未定义 run(argv) 入口")
    entry(list(args))


# =-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=
# hzgt install
# =-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=-=
_TSINGHUA_INDEX = "https://pypi.tuna.tsinghua.edu.cn/simple"


@click.command(
    context_settings={**__HELP_CTRL_SET_DICT, "ignore_unknown_options": True},
    epilog="",
)
@click.argument('extra', type=click.Choice(list(EXTRAS)), required=False)
@click.option('-n', '--dry-run', is_flag=True, help='只显示安装命令，不实际执行')
@click.argument('pip_args', nargs=-1, type=click.UNPROCESSED)
def install(extra, dry_run, pip_args):
    """把可选能力安装到当前 Python 环境（默认使用清华镜像）。

    \b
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
        click.echo("可用 EXTRA：")
        for key, packages in EXTRAS.items():
            click.echo(f"  {key:<11} {' '.join(packages)}")
        return

    packages = EXTRAS[extra]
    pip_args = list(pip_args)
    cmd = [sys.executable, '-m', 'pip', 'install', *packages]

    # 用户显式指定镜像时以用户为准，否则默认清华源
    has_index = any(
        arg in ('-i', '--index-url') or arg.startswith(('--index-url=', '-i='))
        for arg in pip_args
    )
    if not has_index:
        cmd.extend(['-i', _TSINGHUA_INDEX])
    cmd.extend(pip_args)

    click.echo(f"当前环境: {sys.executable}")
    click.echo("将要安装: " + " ".join(packages))
    click.echo("执行命令: " + " ".join(cmd))
    if dry_run:
        return

    if importlib.util.find_spec('pip') is None:
        raise click.ClickException("当前环境没有 pip，无法安装依赖")

    completed = subprocess.run(cmd)
    if completed.returncode != 0:
        raise click.ClickException(f"安装失败，pip 退出码 {completed.returncode}")
    click.echo("安装完成。")


__losf.add_command(ftps)
__losf.add_command(fs)
__losf.add_command(docs)
__losf.add_command(ips)
__losf.add_command(demos)
__losf.add_command(install)

if __name__ == "__main__":
    __losf()
