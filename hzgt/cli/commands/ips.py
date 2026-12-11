"""hzgt ips 命令：查看本机网络接口。"""

import click

from ...net.ipss import getip
from ..base import __HELP_CTRL_SET_DICT
from ..ui.console import console
from ..ui.formatting import _format_output
from ..ui.help import CanvasCommand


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
