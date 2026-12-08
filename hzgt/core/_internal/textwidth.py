# -*- coding: utf-8 -*-
"""文本显示宽度辅助（core 内部实现）。

按 Unicode East Asian Width 计算终端显示宽度，并提供按宽度前缀/后缀截取；
供 :func:`hzgt.core.fileop.truncate_fname` 使用。
"""

import unicodedata


def _char_width(char: str) -> int:
    """
    返回单个字符的显示宽度，基于Unicode East Asian Width属性。

    组合附加符号（如重音）宽度为 0，全角/宽字符为 2，其余为 1。

    :param char: 单个字符
    :return: 显示宽度（0/1/2）
    """
    code = ord(char)
    # 常见范围
    if code <= 0x7F:  # ASCII
        return 1
    if unicodedata.combining(char):
        return 0
    # 使用unicodedata获取East Asian Width
    ea = unicodedata.east_asian_width(char)
    if ea in ('F', 'W'):  # Fullwidth, Wide
        return 2
    if ea == 'A':  # Ambiguous
        # 说明：本实现统一按半角(宽度1)处理，与下方 Na/H/N 一致。
        # 若需要中文环境下按全角(宽度2)处理，应改为可配置项（属行为变化）。
        return 1
    # 其他：Na, H, N 都视为半角
    return 1


def _str_width(s: str) -> int:
    """返回字符串的总显示宽度"""
    return sum(_char_width(ch) for ch in s)


def _split_prefix_by_width(s: str, max_width: int) -> str:
    """
    从字符串开头截取，使得截取部分的显示宽度不超过 max_width。
    不会切分一个完整字符（如汉字）。
    """
    width = 0
    for i, ch in enumerate(s):
        w = _char_width(ch)
        if width + w > max_width:
            return s[:i]
        width += w
    return s


def _split_suffix_by_width(s: str, max_width: int) -> str:
    """
    从字符串末尾截取，使得截取部分的显示宽度不超过 max_width。
    """
    width = 0
    # 从后往前遍历
    for i in range(len(s) - 1, -1, -1):
        w = _char_width(s[i])
        if width + w > max_width:
            return s[i + 1:]
        width += w
    return s
