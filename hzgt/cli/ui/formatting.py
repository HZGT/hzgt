# -*- coding: utf-8 -*-
"""命令行输出格式化辅助（内部实现）。

集中放置 click 换行补丁、IP 结果格式化与纯文本表格渲染，供
:mod:`hzgt.cmdline` 的各子命令复用。
"""

import json
import typing

import click
import click.formatting

try:
    from click._compat import term_len
    from click._textwrap import TextWrapper
except ImportError:  # click < 8 不提供这些内部模块
    term_len = None
    TextWrapper = None

from ...core import TerminalCanvas
from ...net.ipss import getip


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

def _resolve_res(res):
    """把 ``hzgt ips`` 的索引写法解析成实际 IP，其余值原样返回。"""
    tempips = getip()
    if isinstance(res, str) and res.lstrip('-').isdigit():
        index = int(res)
        if str(index) == res and -len(tempips) <= index < len(tempips):
            return tempips[index]
    return res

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

def _render_grid_table(headers, rows, border=None, header=None, cell=None):
    """渲染纯文本 grid 表格，支持单元格内换行与 CJK 宽度对齐。

    不依赖 tabulate：列宽按各列最大显示宽度计算，多行单元格按行展开，
    保证 ``hzgt ips -t`` 在终端与重定向/管道（非 TTY）下都能得到可读输出。

    ``border/header/cell`` 是可选的着色回调：``border(text)`` 作用于整条
    边框，``header(text)`` 作用于表头单元格，``cell(column_index, text)``
    作用于数据单元格。宽度计算基于 ANSI 无关的显示宽度，因此先补空格再
    着色不会破坏对齐。
    """
    cols = len(headers)
    rows = [[("" if c is None else str(c)) for c in row] for row in rows]

    # 每列宽度 = max(表头宽度, 该列所有单元格各行的显示宽度)
    widths = [_display_width(h) for h in headers]
    for row in rows:
        for ci, value in enumerate(row):
            for sub in value.split("\n"):
                w = _display_width(sub)
                if w > widths[ci]:
                    widths[ci] = w

    def _border(left, mid, right):
        text = left + mid.join("─" * w for w in widths) + right
        return border(text) if border else text

    def _render_row(cells, is_header=False):
        sub_lines = [c.split("\n") for c in cells]
        height = max((len(s) for s in sub_lines), default=1)
        out = []
        for r in range(height):
            parts = []
            for ci in range(cols):
                line = sub_lines[ci][r] if r < len(sub_lines[ci]) else ""
                padded = _pad_cell(line, widths[ci])
                if is_header and header:
                    padded = header(padded)
                elif cell:
                    padded = cell(ci, padded)
                parts.append(padded)
            out.append("│" + "│".join(parts) + "│")
        return "\n".join(out)

    lines = [_border("┌", "┬", "┐")]
    lines.append(_render_row(headers, is_header=True))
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


_patch_click_wrap_text()
