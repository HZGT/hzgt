# -*- coding: utf-8 -*-
"""INI 文件读写：嵌套字典与 ini 文本互相转换。

- :func:`readini`：读取 ini 为嵌套字典，数字字符串自动转成 ``int`` / ``float``，
  可选展开值里的 ``${VAR}`` / ``%VAR%`` 环境变量占位符，可选保留注释；
- :func:`saveini`：把嵌套字典写回 ini 文件，文件名缺少 ``.ini`` 后缀时自动补全，
  收到 :class:`IniDict` 时会一并写回注释；
- :class:`IniDict`：带 ``comments`` 的字典，用于注释的读取与写回。

底层解析与序列化来自 ini-parser 2.0.1（MIT 许可），内联在
``hzgt/tools/__library/__ini_parser.py``。
"""

import os

from ..core.fileop import ensure_file, ensure_suffix
from .__library.__ini_parser import IniData, parse, stringify

__all__ = ["IniDict", "readini", "saveini"]

_COMMENT_PREFIXES = ("#", ";")


class IniDict(dict):
    """带注释的 ini 数据。

    与普通 ``dict`` 用法一致，额外提供 ``comments``：

    - ``comments["键名"]``：该键（或子节）前面的注释行列表；
    - ``comments[""]``：该层末尾的注释行。

    :func:`readini` 在 ``keep_comments=True`` 时返回该类型；
    :func:`saveini` 接收该类型时会自动把注释写回文件。
    """

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.comments: dict[str, list[str]] = {}


def _comment_lines(value) -> list[str]:
    """把注释整理成带前缀的多行列表。

    支持单行字符串、多行字符串和字符串列表；每行缺少 ``#`` / ``;`` 前缀时
    自动补 ``# ``，空行忽略。
    """
    items = value if isinstance(value, (list, tuple)) else [value]
    lines: list[str] = []
    for item in items:
        for raw in str(item).splitlines():
            line = raw.strip()
            if not line:
                continue
            if not line.startswith(_COMMENT_PREFIXES):
                line = "# " + line
            lines.append(line)
    return lines


def _to_inidict(raw: dict) -> IniDict:
    """把解析器的位置式注释转换为按键名索引的 :class:`IniDict`。"""
    node = IniDict()
    positions = getattr(raw, "_comments", {})
    keys = list(raw.keys())
    for index, key in enumerate(keys):
        value = raw[key]
        node[key] = _to_inidict(value) if isinstance(value, dict) else value
        if index in positions:
            node.comments[key] = list(positions[index])
    if len(keys) in positions:
        node.comments[""] = list(positions[len(keys)])
    return node


def _from_inidict(data: dict) -> IniData:
    """把 :class:`IniDict`（或普通 dict）转换为解析器的位置式注释结构。"""
    node = IniData()
    comments = getattr(data, "comments", {}) or {}
    for index, (key, value) in enumerate(data.items()):
        lines = _comment_lines(comments[key]) if comments.get(key) else []
        if lines:
            node._comments[index] = lines
        node[key] = _from_inidict(value) if isinstance(value, dict) else value
    if comments.get(""):
        lines = _comment_lines(comments[""])
        if lines:
            node._comments[len(data)] = lines
    return node


def readini(inifile: str, encoding: str = "utf-8",
            expand_env: bool = False, keep_comments: bool = True) -> dict:
    """
    读取 ini 文件并返回嵌套字典。

    节名成为第一层键，节内的键值成为子字典；数字字符串自动转成
    ``int`` / ``float``，``true/false``、``null`` 转成对应 Python 值。

    :param inifile: ini 文件路径
    :param encoding: 文件编码，默认 ``utf-8``
    :param expand_env: 是否展开值中的 ``${VAR}`` / ``%VAR%`` 环境变量占位符
    :param keep_comments: 是否保留注释。为 ``True`` 时返回 :class:`IniDict`，
        注释保存在各层 ``comments`` 中，可直接交给 :func:`saveini` 写回；
        为 ``False``（默认）时返回普通字典，注释被丢弃。
    :return: 与 ini 结构对应的嵌套字典；``keep_comments=True`` 时为
        :class:`IniDict`
    """
    with open(inifile, encoding=encoding) as fp:
        text = fp.read()
    data = parse(text, preserve_comments=True) if keep_comments else parse(text)
    if keep_comments:
        data = _to_inidict(data)
    return _expand_env(data) if expand_env else data


def _expand_env(value):
    """递归展开字符串中的 ``${VAR}`` / ``%VAR%`` 占位符（原地修改）。"""
    if isinstance(value, dict):
        for key, item in value.items():
            value[key] = _expand_env(item)
        return value
    if isinstance(value, str):
        return os.path.expandvars(value)
    return value


def saveini(savename: str, iniconfig: dict, section_prefix: str = "",
            bool_space: bool = True, encoding="utf-8") -> None:
    """
    把嵌套字典保存为 ini 文件。

    字典的嵌套结构会写成 ``[section]`` / ``[section.sub]`` 形式的节；
    文件名没有 ``.ini`` 后缀时会替换为 ``.ini``（``out`` / ``out.txt`` 都会
    变成 ``out.ini``），父目录不存在时自动创建。若 ``iniconfig`` 是
    :class:`IniDict`（或嵌套了 :class:`IniDict`），其 ``comments`` 会写到
    对应键或子节前面。

    注释内容缺少 ``#`` / ``;`` 前缀时会自动补 ``# ``；一个注释元素可以是
    多行字符串，会按行写成多行注释。

    :param savename: 保存文件名，可不含 ``.ini`` 后缀
    :param iniconfig: 待保存的嵌套字典；``IniDict`` 会保留注释
    :param section_prefix: 所有节名的统一前缀，默认为空
    :param bool_space: 等号两边是否加空格，默认 ``True``
    :param encoding: 文件编码，默认 ``utf-8``
    """
    savename = ensure_suffix(os.fspath(savename), suffix=".ini")
    ensure_file(savename)

    with open(savename, "w", encoding=encoding) as fp:
        fp.write(stringify(_from_inidict(iniconfig),
                           section=section_prefix,
                           whitespace=bool_space))
