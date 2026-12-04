"""INI 文件读写：嵌套字典 ↔ ini 文本。

``readini`` 自动把数字转成 int/float；``saveini`` 自动补 ``.ini`` 后缀。
"""

import os

from .__library.__ini_parser import __parse, __ini_dict, __stringify


def readini(inifile: str, encoding: str = "utf-8",
            expand_env: bool = False) -> dict:
    """
    读取 ini 文件 返回字典

    :param inifile: ini 文件路径
    :param encoding: 编码 默认 utf-8
    :param expand_env: 是否展开值中的环境变量占位符（如 ``${HZGT_MYSQL_PASSWORD}``）
    :return: dict ini 对应嵌套字典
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
    保存嵌套字典为ini文件

    :param savename: 保存文件名 可不包含后缀名 .ini
    :param iniconfig: 嵌套字典
    :param section_prefix: ini文件的 section 部分前缀 默认为空[即不添加前缀]
    :param bool_space: 等号前后是否添加空格 默认为 True[即默认添加空格]
    :param encoding: 编码 默认 utf-8
    :return: None
    """
    file_name, extension = os.path.splitext(savename)
    if ".ini" != extension:
        savename = savename + ".ini"

    with open(savename, "w+", encoding=encoding) as fp:
        fp.write(__stringify(__ini_dict(iniconfig),
                             section=section_prefix,  # 各项前缀
                             whitespace=bool_space  # 等号两边是否添加空格
                             )
                 )
