"""示例程序集合。

``hzgt/demos/`` 下的每个模块都是一个独立 demo，只要定义 ``run(argv=None)``，
命令行就会自动发现，无需注册：

    hzgt demos
    hzgt demos terminal
    hzgt demos terminal --diagnose
"""

import pkgutil


def available_demos():
    """返回 demos 包内可用的模块名，忽略下划线开头的内部模块。"""
    return sorted(
        module.name for module in pkgutil.iter_modules(__path__)
        if not module.name.startswith('_')
    )
