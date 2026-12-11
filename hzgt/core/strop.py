# -*- coding: utf-8 -*-
"""字符串辅助：变量打印 ``pic`` 与 ANSI 彩色输出 ``restrop``。"""
import re

from ._internal.constants import STYLE
from .decorator import vargs
from ._internal.rgb import _is_valid_rgb_tuple
from ._internal.srcargs import extract_arguments


def pic(*args):
    """
    打印 / 返回一组变量的「名字、类型、值」三元组列表。

    最简用法（调试时快速看值）::

        from hzgt import pic

        a, b = 1, "hi"
        print(pic(a, b))
        # [('a', 'int', 1), ('b', 'str', 'hi')]

    返回结构固定为 ``[(变量名, 类型名, 值), ...]``，顺序与传入参数一致，
    可直接解包或转成字典::

        rows = pic(user, token)
        for name, tname, value in rows:
            print(f"{name}: {tname} = {value!r}")

        dict((n, v) for n, _, v in rows)

    **变量名是怎么来的**：函数会读取调用处的源码行（及其上下 3 行），
    定位 ``pic(`` 后按括号层级切分实参文本，作为变量名。因此：

    - 直接传变量：名字就是变量名，如 ``pic(a)`` → ``'a'``
    - 传表达式：名字是表达式原文，如 ``pic(a + b)`` → ``'a + b'``
    - 换行 / 嵌套调用：按括号配对解析，通常能正确处理
    - 拿不到源码（交互式 ``exec``、``eval``、冻结打包、源码被裁剪）或
      解析结果与实参个数对不上：整体回退为 ``arg0``、``arg1``……

    回退不抛异常，调试代码可以放心留在临时脚本里；但**不要依赖返回的
    变量名做业务逻辑**，它本质是尽力而为的调试辅助。

    :param *args: 任意数量的待观察变量 / 表达式
    :return: ``list[tuple[str, str, Any]]``，每项为
        ``(变量名, 类型名, 值)``；无法解析变量名时名字为 ``arg{i}``
    """
    try:
        strvns = extract_arguments(args)
        strvns = [re.sub(r'\s+', ' ', name).strip() for name in strvns]
        if len(strvns) != len(args):
            strvns = [f'arg{i}' for i in range(len(args))]
    except Exception:
        strvns = [f'arg{i}' for i in range(len(args))]

    _temp_list = []
    for name, arg in zip(strvns, args):
        type_name = type(arg).__name__
        _temp_list.append((name, type_name, arg))

    return _temp_list


def _sgr_style(m: int, f: int, b: int,
               f256: int, b256: int,
               frgb: tuple, brgb: tuple) -> str:
    """把样式/颜色参数拼成 SGR 码（不含 ``\\033[`` 与 ``m``）。"""
    str_mode = f"{STYLE['mode'][m]}" if STYLE['mode'].get(m) else ''

    # 前景色：frgb > f256 > 预设
    if frgb is not None:
        if not _is_valid_rgb_tuple(frgb):
            raise ValueError(f"`frgb={frgb}` 颜色参数无效")
        str_fore = f'38;2;{frgb[0]};{frgb[1]};{frgb[2]}'
    elif f256 is not None:
        if type(f256) is not int or not (0 <= f256 <= 255):
            raise ValueError(f"`f256={f256}` 必须是 0-255 的整数")
        str_fore = f'38;5;{f256}'
    else:
        str_fore = f"{STYLE['fore'][f]}" if STYLE['fore'].get(f) else ''

    # 背景色：brgb > b256 > 预设
    if brgb is not None:
        if not _is_valid_rgb_tuple(brgb):
            raise ValueError(f"`brgb={brgb}` 颜色参数无效")
        str_back = f'48;2;{brgb[0]};{brgb[1]};{brgb[2]}'
    elif b256 is not None:
        if type(b256) is not int or not (0 <= b256 <= 255):
            raise ValueError(f"`b256={b256}` 必须是 0-255 的整数")
        str_back = f'48;5;{b256}'
    else:
        str_back = f"{STYLE['back'][b]}" if STYLE['back'].get(b) else ''

    return ';'.join(s for s in [str_mode, str_fore, str_back] if s)


@vargs({"m": set(STYLE["mode"].keys()), "f": set(STYLE["fore"].keys()), "b": set(STYLE["back"].keys())})
def restrop(text="", m: int = 0, f: int = 1, b: int = 0,
            f256: int = None, b256: int = None,
            frgb: tuple[int, int, int] = None,
            brgb: tuple[int, int, int] = None,
            bool_autoreset: bool = True):
    """
    返回带 ANSI 颜色 / 样式控制的字符串。

    三种指定颜色的方式，优先级 ``frgb > f256 > f``（背景同理）::

        restrop("x", f=1)                 # 别名：红
        restrop("x", f=31)                # 原始码：红（等价）
        restrop("x", f256=208)            # 256 色板：橙
        restrop("x", frgb=(255, 128, 0))  # 真彩色：任意 RGB

    预设色码（``f`` / ``b``）同时接受别名和原始 ANSI 码值：

    - 基础 8 色：别名 ``0-7``，原始码 ``30-37``（前景）/ ``40-47``（背景）
    - 亮色 8 色：别名 ``10-17``，原始码 ``90-97``（前景）/ ``100-107``（背景）
    - 默认色：别名 ``9``，原始码 ``39``（前景）/ ``49``（背景）

    因此 ``restrop("x", f=1)`` 和 ``restrop("x", f=31)`` 输出相同。

    ``f256`` / ``b256`` 取 ``0-255``，对应 ``38;5;n`` / ``48;5;n``：

    - ``0-15``：标准 16 色（具体 RGB 随终端略有差异）
    - ``16-231``：6×6×6 色立方，``n = 16 + 36r + 6g + b``（``r,g,b ∈ 0..5``）
    - ``232-255``：24 级灰阶

    注意：``38`` / ``48`` 是扩展色入口，不能单独作为 ``f`` / ``b`` 的值，
    需要扩展色时请用 ``f256`` / ``frgb``（背景同理）。

    **行内多段拼接**：默认 ``bool_autoreset=True``，每段都自带 reset，
    直接拼接不会串色，适合大多数场景::

        line = restrop("OK ", f=2) + restrop("FAIL", f=1)

    若希望多段共用一套样式、只在末尾收尾（减少转义码、便于统一换行）::

        line = (
            restrop("[", f=7, bool_autoreset=False)
            + restrop("tag", m=1, f=4, bool_autoreset=False)
            + restrop("]", f=7, bool_autoreset=True)
        )

    注意：``bool_autoreset=False`` 时**末尾没有 reset**，颜色会泄漏到后续
    输出（包括 shell 提示符），务必由外层补上 ``\\033[0m``，或再套一次
    ``restrop`` 收尾（默认bool_autoreset=True）。

    颜色码只在终端生效；重定向到文件或管道时终端会自行忽略，写入文件的
    是裸转义序列，需要干净文本请自行判断 ``isatty()`` 或改用非彩色输出。

    :param text: 待着色的文本（任意对象会按 ``str`` 拼接）

    :param m: 样式模式，取值见下方「模式表」，默认 ``0`` 无样式

    :param f: 字体颜色，取值见下方「颜色表」，默认 ``1`` 红色；
        传 ``frgb`` 时被忽略
    :param b: 背景颜色，取值见下方「颜色表」，默认 ``0`` 黑色；
        传 ``brgb`` 时被忽略

    :param f256: 256 色前景索引，``0-255`` 整数；非法值抛 ``ValueError``
    :param b256: 256 色背景索引，``0-255`` 整数；非法值抛 ``ValueError``

    :param frgb: RGB 字体颜色，三元组 ``(r, g, b)``，每项 ``0-255`` 整数；
        提供时优先于 ``f``。非法值抛 ``ValueError``
    :param brgb: RGB 背景颜色，三元组 ``(r, g, b)``，每项 ``0-255`` 整数；
        提供时优先于 ``b``。非法值抛 ``ValueError``

    :param bool_autoreset: 是否在末尾自动追加 reset（``\\033[0m``）。
        默认 ``True``，返回值自带收尾，颜色不会泄漏到后续文本；
        设为 ``False`` 时不追加，用于「行内多段拼接、由外层统一收尾」的
        场景，此时调用方需自行补 ``\\033[0m``

    :return: 着色后的字符串；无有效样式时原样返回 ``str(text)``

显示模式映射 (mode)
-------------------
键即 SGR 标准码值，值与键一一对应。

=====  ============================================
 SGR码  样式说明
=====  ============================================
   0    默认样式（清除所有格式效果）
   1    粗体 / 高亮显示
   2    弱化显示（暗色效果，终端兼容性有限）
   3    斜体（部分终端模拟器支持）
   4    单下划线
   5    缓慢闪烁（Shell 环境有效，未广泛兼容）
   6    快速闪烁（Shell 环境有效，未广泛兼容）
   7    反白显示（前景色与背景色互换）
   8    前景隐藏（Shell 环境有效，未广泛兼容）
   9    删除线
  21    双下划线（部分终端模拟器支持）
  52    外边框（颜色跟随前景色，部分终端支持）
  53    上划线（部分终端模拟器支持）
=====  ============================================

前景色映射 (fore)
-----------------
支持两类键索引，最终取值均为标准 ANSI 前景色 SGR 码：
- 别名键（0 ~ 17）：简化数字索引，兼容基础 8 色与高亮 8 色
- 原始码键（30/31/.../97）：直接使用 ANSI 标准码值作为键

======  ======  ==============================
别名键  ANSI码  颜色说明
======  ======  ==============================
   0     30     黑色
   1     31     红色
   2     32     绿色
   3     33     黄色
   4     34     蓝色
   5     35     紫红色（洋红）
   6     36     青蓝色（青色）
   7     37     灰白色（浅灰色）
   9     39     终端默认前景色
  10     90     亮黑色（深灰色）
  11     91     亮红色
  12     92     亮绿色
  13     93     亮黄色
  14     94     亮蓝色
  15     95     亮紫红色（亮洋红）
  16     96     亮青蓝色（亮青色）
  17     97     亮白色
======  ======  ==============================

除别名外，也可直接用原始 ANSI 码（30~37、39、90~97）作为键取值，值与键相等。

背景色映射 (back)
-----------------
与前景色逻辑完全一致，支持别名键与原始 ANSI 码键，取值为标准背景色 SGR 码。

======  ======  ==============================
别名键  ANSI码  颜色说明
======  ======  ==============================
   0     40     黑色
   1     41     红色
   2     42     绿色
   3     43     黄色
   4     44     蓝色
   5     45     紫红色（洋红）
   6     46     青蓝色（青色）
   7     47     灰白色（浅灰色）
   9     49     终端默认背景色
  10    100     亮黑色（深灰色）
  11    101     亮红色
  12    102     亮绿色
  13    103     亮黄色
  14    104     亮蓝色
  15    105     亮紫红色（亮洋红）
  16    106     亮青蓝色（亮青色）
  17    107     亮白色
======  ======  ==============================

除别名外，也可直接用原始 ANSI 码（40~47、49、100~107）作为键取值，值与键相等。

    预设码在终端主题下显示可能不同；需要精确配色时优先用 ``frgb`` /
    ``brgb``。
    """
    style_code = _sgr_style(m, f, b, f256, b256, frgb, brgb)
    start_seq = f'\033[{style_code}m' if style_code else ''
    end_seq = f'\033[{STYLE["end"][0]}m' if (start_seq and bool_autoreset) else ''

    return f'{start_seq}{text}{end_seq}'
