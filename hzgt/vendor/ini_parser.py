# -*- coding: utf-8 -*-
"""ini-parser 2.0.1 的内联副本（MIT 许可），仅供 :mod:`hzgt.config.ini` 使用。

- :class:`IniData`：``dict`` 子类，额外用 ``_comments`` 保存各位置的注释；
- :func:`parse`：ini 文本转嵌套字典；
- :func:`stringify`：嵌套字典转 ini 文本。

相对原版增加了 ``preserve_comments`` 支持，并修正了子节注释的写入位置。
原项目：https://pypi.org/project/ini-parser/
"""

import json
import re

__version__ = '2.0.1'

__all__ = ["IniData", "parse", "stringify", "safe", "unsafe", "EMPTY_KEY_SENTINEL"]


class IniData(dict):
    """带注释的字典，``_comments`` 以位置索引记录该位置前面的注释行。"""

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


def stringify(obj, section=None, whitespace=True):
    """把嵌套字典序列化为 ini 文本。"""
    children = []
    child_comments = {}
    out = ''
    separator = ' = ' if whitespace else '='
    comments = dict(obj._comments) if isinstance(obj, IniData) else {}

    for i, (k, v) in enumerate(obj.items()):
        if i in comments:
            if isinstance(v, dict):
                # 子节注释写到它自己的 [节名] 前面，不堆在父层开头
                child_comments[k] = comments.pop(i)
            else:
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
        child = stringify(obj[k], section=child_section, whitespace=whitespace)
        if k in child_comments:
            child = ''.join(comment + '\n' for comment in child_comments[k]) + child
        if len(out) and len(child):
            out += '\n'
        out += child

    return out


def _dot_split(string):
    return re.sub(r'\\\.', '\u0001', string).split('.')


EMPTY_KEY_SENTINEL = object()


def parse(string, on_empty_key=EMPTY_KEY_SENTINEL, preserve_comments=False):
    """把 ini 文本解析为嵌套字典。

    ``preserve_comments=True`` 时返回 :class:`IniData`，注释保存在各层
    ``_comments`` 中，键为当前层的插入位置。
    """
    out = IniData() if preserve_comments else {}
    p = out
    section = None
    pending = []

    def flush(target=None):
        """把暂存的注释挂到 target 的当前位置；空行会按上一节处理。"""
        if pending:
            node = p if target is None else target
            node._comments[len(node)] = node._comments.get(len(node), []) + pending
            pending.clear()

    regex = re.compile(
        r'^(\s*[;#])|^\[([^\]]*)\]$|^([^=]+)(=(.*))?$', re.IGNORECASE,
    )
    lines = re.split(r'\r\n|\r|\n', string)

    for line in lines:
        if not line.strip():
            # 空行是注释归属的分界：空行前的注释属于上一节
            if preserve_comments:
                flush()
            continue
        match = regex.match(line)
        if not match:
            continue
        if match[1]:
            if preserve_comments:
                pending.append(line)
            continue
        if match[2]:
            if preserve_comments:
                flush(out)
            section = unsafe(match[2])
            p = out[section] = out.get(
                section, IniData() if preserve_comments else {},
            )
            continue
        if preserve_comments:
            flush()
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
        value = _parse_scalar(value)
        _set_value(p, key, value)

    if preserve_comments:
        flush()

    # 先把位置式注释转成键名，便于子节重组后重新落位
    named_comments: dict[str, list[str]] = {}
    tail_comments: list[str] = []
    if preserve_comments:
        keys = list(out.keys())
        for pos, lines in out._comments.items():
            if pos < len(keys):
                named_comments[keys[pos]] = list(lines)
            elif pos == len(keys):
                tail_comments = list(lines)
        out._comments = {}

    moved = _merge_dotted_keys(out, preserve_comments)
    if preserve_comments:
        _restore_comments(out, named_comments, tail_comments, moved)

    return out


def _parse_scalar(value):
    """把 ini 中的布尔/空值字面量转换为 Python 值。"""
    if value in ('true', 'True'):
        return True
    if value in ('false', 'False'):
        return False
    if value in ('null', 'None'):
        return None
    return value


def _set_value(target, key, value):
    """写入键值，处理 ``key[]`` 形式的数组语义。"""
    # Convert keys with '[]' suffix to an array
    if len(key) > 2 and key[-2:] == '[]':
        key = key[:-2]
        if key not in target:
            target[key] = []
        elif not isinstance(target[key], list):
            target[key] = [target[key]]

    # safeguard against resetting a previously defined
    # array by accidentally forgetting the brackets
    if isinstance(target.get(key), list):
        target[key].append(value)
    else:
        target[key] = value


def _merge_dotted_keys(out, preserve_comments):
    """把 ``{"a.b": {...}}`` 合并为 ``{"a": {"b": {...}}}``。

    返回 ``{原键: (新父节点, 新键名)}``，供注释重新落位。
    """
    # use a filter to return the keys that have to be deleted.
    _out = IniData(out) if preserve_comments else dict(out)
    moved: dict[str, tuple[dict, str]] = {}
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
        if preserve_comments:
            moved[k] = (parent, last_key)
    return moved


def _restore_comments(out, named_comments, tail_comments, moved):
    """把位置式注释重新挂到合并后的键位置上。"""
    for key, lines in named_comments.items():
        parent, last_key = moved.get(key, (out, key))
        siblings = list(parent.keys())
        if last_key in siblings:
            parent._comments[siblings.index(last_key)] = lines
    if tail_comments:
        out._comments[len(out)] = tail_comments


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
