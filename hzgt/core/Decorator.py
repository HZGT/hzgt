# -*- coding: utf-8 -*-
"""通用装饰器：参数校验 ``vargs``、双形态 ``dual_support``、耗时统计 ``gettime``。

- :func:`vargs`：按「参数名 → 有效值集合」校验函数实参；
- :func:`dual_support`：让装饰器工厂同时支持 ``@decorator`` 与 ``@decorator()``；
- :func:`gettime`：打印函数开始 / 结束时间与总耗时，支持嵌套缩进。
"""

import datetime
import inspect
from functools import wraps

__all__ = ["dual_support", "vargs", "gettime"]


def dual_support(decorator_factory):
    """
    将普通装饰器工厂转换为支持 ``@decorator`` 与 ``@decorator()`` 两种写法。

    不带括号时使用工厂函数各参数的默认值。

    >>> from hzgt import dual_support
    >>>
    >>> @dual_support
    >>> def my_decorator(*arg, **kargs):
    ...     pass
    >>>
    """

    @wraps(decorator_factory)
    def wrapper(*args, **kwargs):
        # 单个可调用对象且无其它参数：视为 @decorator 写法，使用默认参数
        if len(args) == 1 and len(kwargs) == 0 and callable(args[0]):
            sig = inspect.signature(decorator_factory)
            defaults = {}
            for param_name, param in sig.parameters.items():
                if param.default is not inspect.Parameter.empty:
                    defaults[param_name] = param.default
            return decorator_factory(**defaults)(args[0])
        return decorator_factory(*args, **kwargs)

    return wrapper


def vargs(valid_params: dict):
    """
    根据有效值集合校验被装饰函数的参数。

    位置参数按函数签名中的参数名匹配；关键字参数按名称直接匹配。
    不在 ``valid_params`` 中的参数不做校验。

    ```
    from hzgt import vargs

    @ vargs({'mode': {'read', 'write', 'append'},
            'type': {'text', 'binary'}, 'u': [1, 2, 3]})
    def process_data(mode, type, u="1"):
        print(f"Processing data in {mode} mode and {type} type, {u}")

    process_data(mode="read", type="text", u="2")  # 正常执行
    process_data(mode='read', type='text')        # 正常执行
    # process_data(mode='delete', type='binary') # 抛出 ValueError
    ```

    :param valid_params: 字典，键为参数名，值为该参数允许的取值集合 / 列表
    :raises ValueError: 实参不在对应的有效值集合中
    """

    def decorator(func):
        def find_original_function(f):
            if hasattr(f, '__wrapped__'):
                return find_original_function(f.__wrapped__)
            return f

        original_func = find_original_function(func)

        @wraps(func)
        def wrapper(*args, **kwargs):
            func_args = original_func.__code__.co_varnames[:original_func.__code__.co_argcount]

            # 位置参数：按签名中的参数名匹配；超出命名参数的部分（*args）不校验
            for i, arg in enumerate(args):
                if i >= len(func_args):
                    break
                if func_args[i] in valid_params and arg not in valid_params[func_args[i]]:
                    raise ValueError(
                        f"值 `{func_args[i]} = {arg}` 无效: 有效集合为: {valid_params[func_args[i]]}")

            # 关键字参数：按名称匹配
            for param_name, valid_set in valid_params.items():
                if param_name in kwargs and kwargs[param_name] not in valid_set:
                    raise ValueError(
                        f"值 `{param_name} = {kwargs[param_name]}` 无效: 有效集合为: {valid_set}")

            return func(*args, **kwargs)

        return wrapper

    return decorator


class __IndentLogger:
    def __init__(self):
        self.indent_level = 0

    def log(self, message, end="\n"):
        print(" " * self.indent_level * 1 + message, end=end)

    def inc_indent(self):
        self.indent_level += 1

    def dec_indent(self):
        if self.indent_level > 0:
            self.indent_level -= 1


__indent_logger = __IndentLogger()
del __IndentLogger


@dual_support
@vargs({"precision": [i for i in range(0, 10)]})
def gettime(precision=6, date_format='%Y-%m-%d %H:%M:%S.%f'):
    """
    打印被装饰函数的开始时间、结束时间与总耗时。

    可写成 ``@gettime`` 或 ``@gettime(precision=3)``；嵌套调用时按层级缩进。

    :param precision: 耗时保留的小数位数，取值 ``0-9``
    :param date_format: 时间字符串格式，默认精确到微秒
    :raises ValueError: ``precision`` 不在 ``0-9`` 范围内
    """

    def decorator(func):
        @wraps(func)
        def wrapper(*args, **kwargs):
            start_time = datetime.datetime.now()
            start_str = start_time.strftime(date_format)
            module_name = func.__module__
            func_name = func.__name__

            __indent_logger.log(f"\n开始时间 {start_str} {module_name}.{func_name}")
            __indent_logger.inc_indent()
            try:
                return func(*args, **kwargs)
            finally:
                # 无论成功还是抛异常，都输出结束时间并恢复缩进
                end_time = datetime.datetime.now()
                end_str = end_time.strftime(date_format)
                spent_time = (end_time - start_time).total_seconds()
                __indent_logger.dec_indent()
                __indent_logger.log(
                    f"结束时间 {end_str} {module_name}.{func_name} 总耗时 {spent_time:.{precision}f} s")

        return wrapper

    return decorator
