# 常量：`CONST`

导入：

```python
from hzgt.core.CONST import (
    PLATFORM, CURRENT_USERNAME, PYTHON_VERSION, LOG_LEVEL, STYLE, ANSI,
    get_platform, get_current_username, get_python_version,
    get_default_encoding, get_system_default_encoding,
)
```

## 常量

| 名称 | 说明 |
|---|---|
| `PLATFORM` | `sys.platform` 快照 |
| `CURRENT_USERNAME` | 当前用户名快照 |
| `PYTHON_VERSION` | `(major, minor, micro)` 快照 |
| `CURRENT_SYSTEM_DEFAULT_ENCODING` / `DEFAULT_ENCODING` | 编码快照 |
| `LOG_LEVEL` | `{"debug": 10, ...}` 等级映射 |
| `STYLE` | **只读** ANSI 样式映射（`MappingProxyType`），`restrop` 内部消费它 |
| `ANSI` | **只读** ANSI 控制序列映射（`MappingProxyType`），见下方 |

## 动态取值函数

| 函数 | 返回 |
|---|---|
| `get_platform()` | 当前平台字符串 |
| `get_current_username()` | 当前用户名 |
| `get_python_version()` | `(major, minor, micro)` |
| `get_default_encoding()` | 首选编码 |
| `get_system_default_encoding()` | 系统默认编码 |

需要测试或运行中环境变化时用函数；依赖 import 时快照的继续用常量。

```python
from hzgt.core.CONST import get_platform, get_python_version

print(get_platform())
print(get_python_version())
```

`STYLE` 是只读映射，包含颜色/显示模式的 ANSI 码；`restrop` 内部使用它。不要直接修改。

## ANSI 控制序列

`ANSI` 是只读映射，只放 `restrop` 不覆盖的「控制序列」——颜色 / 显示样式请用 `restrop`。
含 `{}` 的是模板，需 `.format(...)` 后使用。

| 键 | 值（示意） | 说明 |
|---|---|---|
| `ESC` | `\033` | 转义起始字符 |
| `CSI` | `\033[` | 控制序列引入符 |
| `RESET` | `\033[0m` | 重置所有 SGR 属性（颜色/样式归位） |
| `CURSOR_TO` | `\033[{};{}H` | 光标定位到 (row, col)，1-based |
| `CLEAR_SCREEN` | `\033[2J\033[H` | 清屏并把光标归位到左上角 |
| `CLEAR_LINE` | `\033[2K` | 清除当前整行 |
| `CLEAR_TO_EOL` | `\033[K` | 清除光标位置到行尾 |
| `HIDE_CURSOR` | `\033[?25l` | 隐藏光标 |
| `SHOW_CURSOR` | `\033[?25h` | 显示光标 |
| `ALT_SCREEN_ON` | `\033[?1049h` | 进入备用屏幕缓冲区 |
| `ALT_SCREEN_OFF` | `\033[?1049l` | 退出备用屏幕缓冲区，恢复原屏幕 |
| `SAVE_CURSOR` | `\033[s` | 保存当前光标位置 |
| `RESTORE_CURSOR` | `\033[u` | 恢复上次保存的光标位置 |
| `SET_TITLE` | `\033]0;{}\007` | 设置终端窗口标题（OSC 0） |

```python
from hzgt.core.CONST import ANSI

# 把光标移到 (3, 5) 写一段文字，然后 reset
print(ANSI["CURSOR_TO"].format(3, 5) + "hello" + ANSI["RESET"])
```

> `CURSOR_TO` / `SET_TITLE` 是带 `{}` 占位的模板，需用 `.format(...)` 取值；
> `SET_TITLE` 的标题若含 `{` / `}`，须先转义为 `{{` / `}}`，否则会被 `str.format` 误解析。

`ANSI` 是只读的低层常量映射，**日常请优先用 `TerminalCanvas` 的语义方法**（`set_title`、`move_to`、`clear` 等，见 [Terminal.md](./Terminal.md)）；组合颜色用 `restrop`。仅在需要自定义底层序列时才直接下标这里的常量。
