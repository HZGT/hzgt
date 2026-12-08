# -*- coding: utf-8 -*-
"""core 包内部实现。

本包只存放基础常量、装饰器、文本/终端/日志/网络等通用辅助实现，
不属于对外公开 API；对外能力请从 :mod:`hzgt.core` 或各功能模块导入。

为方便包内代码复用，本 ``__init__`` 汇总了不依赖上层模块的常用辅助，
在 core 内部可以直接这样导入::

    from ._internal import _str_width, _set_title_seq, get_current_username

导出内容（参数、返回值与异常详见各函数自身的 docstring）：

- 环境常量：``get_current_username()`` / ``get_platform()`` /
  ``get_python_version()`` / ``get_system_default_encoding()`` /
  ``get_default_encoding()``，均无参数，返回对应字符串。
- 文本宽度：``_char_width(char)`` 返回单字符显示宽度；
  ``_str_width(text)`` 返回总宽度；``_split_prefix_by_width(text, width)``
  与 ``_split_suffix_by_width(text, width)`` 按宽度截取前缀/后缀。
- ANSI 序列：``_ansi_len(text)`` 返回可见宽度；``_esc_char()`` 返回 ESC；
  ``_reset_seq()`` / ``_clear_screen_seq()`` / ``_clear_line_seq()`` /
  ``_clear_to_eol_seq()`` / ``_cursor_to_seq(row, col)`` /
  ``_hide_cursor_seq()`` / ``_show_cursor_seq()`` /
  ``_alt_screen_on_seq()`` / ``_alt_screen_off_seq()`` /
  ``_save_cursor_seq()`` / ``_restore_cursor_seq()`` /
  ``_set_title_seq(title)`` 返回相应控制序列字符串。
- 其它：``_is_valid_rgb_tuple(value)`` 校验 RGB 三元组；
  ``extract_arguments(...)`` 从调用栈提取实参；
  ``_cached_type_hints(func)`` 缓存类型注解；
  ``_ThreadLocalStack`` 线程局部栈；``_StderrCollector`` 收集子进程 stderr。

不要在本文件导入 ``logsetup`` / ``loghandlers`` / ``netif``：它们依赖上层
``core`` 模块或可选依赖 ``psutil``，会破坏导入顺序或引入额外依赖。
"""

from .ansi import (
    _alt_screen_off_seq,
    _alt_screen_on_seq,
    _ansi_len,
    _clear_line_seq,
    _clear_screen_seq,
    _clear_to_eol_seq,
    _cursor_to_seq,
    _esc_char,
    _hide_cursor_seq,
    _reset_seq,
    _restore_cursor_seq,
    _save_cursor_seq,
    _set_title_seq,
    _show_cursor_seq,
)
from .constants import (
    get_current_username,
    get_default_encoding,
    get_platform,
    get_python_version,
    get_system_default_encoding,
)
from .process import _StderrCollector
from .reflect import _ThreadLocalStack, _cached_type_hints
from .rgb import _is_valid_rgb_tuple
from .srcargs import extract_arguments
from .textwidth import (
    _char_width,
    _split_prefix_by_width,
    _split_suffix_by_width,
    _str_width,
)

__all__ = [
    # 环境常量
    "get_current_username", "get_platform", "get_python_version",
    "get_system_default_encoding", "get_default_encoding",
    # 文本宽度
    "_char_width", "_str_width", "_split_prefix_by_width", "_split_suffix_by_width",
    # ANSI
    "_ansi_len", "_esc_char", "_reset_seq", "_cursor_to_seq",
    "_clear_screen_seq", "_clear_line_seq", "_clear_to_eol_seq",
    "_hide_cursor_seq", "_show_cursor_seq",
    "_alt_screen_on_seq", "_alt_screen_off_seq",
    "_save_cursor_seq", "_restore_cursor_seq", "_set_title_seq",
    # 其它
    "_is_valid_rgb_tuple", "extract_arguments",
    "_cached_type_hints", "_ThreadLocalStack", "_StderrCollector",
]
