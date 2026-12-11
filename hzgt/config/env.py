"""环境变量与 ``.env`` 文件读取。

``AutoConfig`` 通过本模块加载 ``.env`` 并读取环境变量；需要自定义配置
来源时也可以直接复用这里的函数。
"""

import os
import sys
from typing import Optional

from dotenv import load_dotenv

__all__ = ["load_env", "read_env"]


def load_env(envpath: Optional[str] = None) -> None:
    """加载 ``.env`` 文件。

    :param envpath: ``.env`` 文件路径；为 ``None`` 时读取主脚本
        （``sys.argv[0]``）所在目录下的 ``.env``。文件不存在时由
        ``python-dotenv`` 静默忽略。
    """
    if envpath:
        load_dotenv(envpath)
        return
    script_dir = os.path.dirname(os.path.abspath(sys.argv[0]))
    load_dotenv(os.path.join(script_dir, ".env"))


def read_env(name: str) -> Optional[str]:
    """读取环境变量的原始字符串值；不存在时返回 ``None``。"""
    return os.environ.get(name)
