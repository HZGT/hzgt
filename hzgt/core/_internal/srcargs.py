# -*- coding: utf-8 -*-
"""从调用处源码提取实参文本（core 内部实现）。

用于 :func:`hzgt.core.strop.pic` 尽力解析变量名；拿不到源码或解析结果
与实参个数不符时回退为 ``arg0``、``arg1`` 等。
"""

import inspect
import linecache
import re


def extract_arguments(args: tuple) -> list:
    """读取 ``pic(...)`` 调用处的源码，按括号层级切分实参文本。

    :param args: ``pic`` 收到的实参元组，仅用于在解析失败时生成回退名字
    :return: 实参表达式文本列表，通常与 ``args`` 等长
    """
    stacks = inspect.stack()
    caller_frame = stacks[2].frame
    filename = caller_frame.f_code.co_filename
    lineno = caller_frame.f_lineno

    lines = linecache.getlines(filename)
    start_line = max(0, lineno - 3)
    end_line = min(len(lines), lineno + 3)
    context = ''.join(lines[start_line:end_line])

    pattern = re.compile(r'pic\s*\(', re.DOTALL)
    match = pattern.search(context)
    if not match:
        return [f'arg{i}' for i in range(len(args))]

    start_pos = match.end()
    stack = []
    args_str = ""
    for char in context[start_pos:]:
        if char in '([{':
            stack.append(char)
        elif char in ')]}':
            if stack:
                stack.pop()
            if not stack and char == ')':
                break
        args_str += char

    stack = []
    arguments = []
    current_arg = []
    for char in args_str:
        if char in '([{':
            stack.append(char)
            current_arg.append(char)
        elif char in ')]}':
            if stack:
                stack.pop()
            current_arg.append(char)
        elif char == ',' and not stack:
            arguments.append(''.join(current_arg).strip())
            current_arg = []
        else:
            current_arg.append(char)

    if current_arg:
        arguments.append(''.join(current_arg).strip())

    return arguments
