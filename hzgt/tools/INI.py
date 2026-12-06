# -*- coding: utf-8 -*-
"""INI 文件读写：嵌套字典与 ini 文本互相转换。

- :func:`readini`：读取 ini 为嵌套字典，数字字符串自动转成 ``int`` / ``float``，
  可选展开值里的 ``${VAR}`` / ``%VAR%`` 环境变量占位符；
- :func:`saveini`：把嵌套字典写回 ini 文件，文件名缺少 ``.ini`` 后缀时自动补全。

底层解析与序列化来自 ini-parser 2.0.1（MIT 许可），随本模块内联分发。
"""

import os

# ===================================================== ini-parser =====================================================
# 以下内容为 ini-parser 库[版本 2.0.1 / MIT许可] 的内容
# The following is the content of the library called ini-parser [version 2.0.1 / MIT License].
# 详细内容可见: https://pypi.org/project/ini-parser/
# Details are available here: https://pypi.org/project/ini-parser/
import json
import re

__version__ = '2.0.1'


class __ini_dict(dict):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._comments = {}


def _parse_value(value):
    if isinstance(value, str):
        if value.isdigit() or (value.startswith('-') and value[1:].isdigit()):
            return int(value)
        if re.match(r'^\d*\.\d+$', value):
            return float(value)
    return value


def __encode(obj, section=None, whitespace=True):
    children = []
    out = ''
    separator = ' = ' if whitespace else '='
    comments = dict(obj._comments) if isinstance(obj, __ini_dict) else {}

    for i, (k, v) in enumerate(obj.items()):
        if i in comments:
            for comment in comments[i]:
                out += comment + '\n'
            del comments[i]

        if isinstance(v, list):
            if len(v) == 0:
                out += safe(k) + separator + "'[]'" + '\n'
            for item in v:
                out += safe(k + '[]') + separator + safe(item) + '\n'
        elif isinstance(v, dict):
            children.append(k)
        else:
            out += safe(k) + separator + safe(v) + '\n'

    for remaining_comments in comments.values():
        for comment in remaining_comments:
            out += comment + '\n'

    if section:
        out = '[' + safe(section) + ']' + '\n' + out

    for k in children:
        nk = '.'.join(_dot_split(k))
        child_section = (section + '.' if section else '') + nk
        child = __encode(obj[k], section=child_section, whitespace=whitespace)
        if len(out) and len(child):
            out += '\n'
        out += child

    return out


def _dot_split(string):
    return re.sub(r'\\\.', '\u0001', string).split('.')


EMPTY_KEY_SENTINEL = object()


def __decode(string, on_empty_key=EMPTY_KEY_SENTINEL, preserve_comments=False):
    out = __ini_dict() if preserve_comments else {}
    p = out
    section = None
    regex = re.compile(
        r'^(\s*[;#])|^\[([^\]]*)\]$|^([^=]+)(=(.*))?$', re.IGNORECASE,
    )
    lines = re.split(r'[\r\n]+', string)

    for line in lines:
        if not line:
            continue
        match = regex.match(line)
        if not match:
            continue
        if match[1]:
            if preserve_comments:
                p._comments[len(p)] = p._comments.get(len(p), [])
                p._comments[len(p)].append(line)
            continue
        if match[2]:
            section = unsafe(match[2])
            p = out[section] = out.get(
                section, __ini_dict() if preserve_comments else {},
            )
            continue
        key = unsafe(match[3])
        if match[4]:
            if match[5].strip():
                value = _parse_value(unsafe(match[5]))
            elif on_empty_key is EMPTY_KEY_SENTINEL:
                raise ValueError(key)
            else:
                value = on_empty_key
        else:
            value = True
        if value in ('true', 'True'):
            value = True
        elif value in ('false', 'False'):
            value = False
        elif value in ('null', 'None'):
            value = None

        # Convert keys with '[]' suffix to an array
        if len(key) > 2 and key[-2:] == '[]':
            key = key[:-2]
            if key not in p:
                p[key] = []
            elif not isinstance(p[key], list):
                p[key] = [p[key]]

        # safeguard against resetting a previously defined
        # array by accidentally forgetting the brackets
        if isinstance(p.get(key), list):
            p[key].append(value)
        else:
            p[key] = value

    # {a:{y:1},"a.b":{x:2}} --> {a:{y:1,b:{x:2}}}
    # use a filter to return the keys that have to be deleted.
    _out = __ini_dict(out) if preserve_comments else dict(out)
    if preserve_comments:
        _out._comments = out._comments
    for k in _out.keys():
        if (
                not out[k] or
                not isinstance(out[k], dict) or
                isinstance(out[k], list)
        ):
            continue
        # see if the parent section is also an object.
        # if so, add it to that, and mark this one for deletion
        parts = _dot_split(k)
        parent = out
        last_part = parts.pop()  # 最后一个键名（可能含转义的点）
        last_key = re.sub(r'\\\.', '.', last_part)  # 还原转义后的点
        for part in parts:
            if part not in parent or not isinstance(parent[part], dict):
                parent[part] = {}
            parent = parent[part]
        if parent == out and last_key == last_part:
            continue
        parent[last_key] = out[k]
        del out[k]

    return out


def _is_quoted(val):
    return (
            (val[0] == '"' and val[-1] == '"') or
            (val[0] == "'" and val[-1] == "'")
    )


def safe(val):
    if (
            not isinstance(val, str) or
            re.match(r'[=\r\n]', val) or
            re.match(r'^\[', val) or
            (len(val) > 1 and _is_quoted(val)) or
            val != val.strip()
    ):
        return json.dumps(val)

    return val.replace(';', '\\;').replace('#', '\\#')


def unsafe(val):
    val = (val or '').strip()
    if _is_quoted(val):
        # remove the single quotes before calling JSON.parse
        if val[0] == "'":
            val = val[1:-1]
        try:
            val = json.loads(val)
        except json.JSONDecodeError:
            pass
    else:
        # walk the val to find the first not-escaped ; character
        esc = False
        unesc = ''
        for i in range(len(val)):
            c = val[i]
            if esc:
                if c in '\\;#':
                    unesc += c
                else:
                    unesc += '\\' + c
                esc = False
            elif c in ';#':
                break
            elif c == '\\':
                esc = True
            else:
                unesc += c
        if esc:
            unesc += '\\'
        return unesc.strip()
    return val


__parse = __decode
__stringify = __encode

# 以上内容为 ini-parser 库[版本 2.0.1 / MIT许可] 的内容
# The above is the content of the library called ini-parser [version 2.0.1 / MIT License].
# ===================================================== ini-parser =====================================================


def readini(inifile: str, encoding: str = "utf-8",
            expand_env: bool = False) -> dict:
    """
    读取 ini 文件并返回嵌套字典。

    节名成为第一层键，节内的键值成为子字典；数字字符串自动转成
    ``int`` / ``float``，``true/false``、``null`` 转成对应 Python 值。

    :param inifile: ini 文件路径
    :param encoding: 文件编码，默认 ``utf-8``
    :param expand_env: 是否展开值中的 ``${VAR}`` / ``%VAR%`` 环境变量占位符
    :return: 与 ini 结构对应的嵌套字典
    """
    with open(inifile, encoding=encoding) as fp:
        data = __parse(fp.read())
    return _expand_env(data) if expand_env else data


def _expand_env(value):
    """递归展开字符串中的 ``${VAR}`` / ``%VAR%`` 占位符。"""
    if isinstance(value, dict):
        return {key: _expand_env(item) for key, item in value.items()}
    if isinstance(value, str):
        return os.path.expandvars(value)
    return value


def saveini(savename: str, iniconfig: dict, section_prefix: str = "",
            bool_space: bool = True, encoding="utf-8") -> None:
    """
    把嵌套字典保存为 ini 文件。

    字典的嵌套结构会写成 ``[section]`` / ``[section.sub]`` 形式的节；
    文件名没有 ``.ini`` 后缀时会自动追加。

    :param savename: 保存文件名，可不含 ``.ini`` 后缀
    :param iniconfig: 待保存的嵌套字典
    :param section_prefix: 所有节名的统一前缀，默认为空
    :param bool_space: 等号两边是否加空格，默认 ``True``
    :param encoding: 文件编码，默认 ``utf-8``
    """
    _, extension = os.path.splitext(savename)
    if ".ini" != extension:
        savename = savename + ".ini"

    with open(savename, "w+", encoding=encoding) as fp:
        fp.write(__stringify(__ini_dict(iniconfig),
                             section=section_prefix,
                             whitespace=bool_space))
