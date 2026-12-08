# 字符串：`pic` / `restrop`

`pic` 用于拼接文本片段，`restrop` 用于按模式、前景/背景色、256 色或 RGB 重新设置文本样式。

导入：

```python
from hzgt.core import pic, restrop
```

## `restrop`

```python
def restrop(text, m: int = 0, f: int = 1, b: int = 0,
            f256: Optional[int] = None, b256: Optional[int] = None,
            frgb: Optional[Tuple[int, int, int]] = None,
            brgb: Optional[Tuple[int, int, int]] = None,
            bool_autoreset: bool = True) -> str
```

| 参数 | 说明 |
|---|---|
| `text` | 要着色的文本 |
| `m` | 显示模式：0 默认、1 粗体、2 弱化、3 斜体、4 下划线、5/6 闪烁、7 反白、8 隐藏、9 删除线、21 双下划线、52 外框、53 上划线 |
| `f` | 前景色：0 黑、1 红、2 绿、3 黄、4 蓝、5 紫、6 青、7 白、9 默认 |
| `b` | 背景色：0-7 同前景，9 默认 |
| `f256` / `b256` | 256 色板索引，`0-255` 整数；越界抛 `ValueError` |
| `frgb` / `brgb` | `(r, g, b)` 真彩色，优先于预设色 |
| `bool_autoreset` | 末尾是否自动追加 `\033[0m`：`True`（默认）自带收尾、不泄色；`False` 不追加，用于行内多段拼接后由外层统一 reset |

颜色优先级为 `frgb > f256 > f`（背景同理 `brgb > b256 > b`）。

返回带 ANSI 转义的字符串；`frgb/brgb` 不是三元组或分量越界时抛 `ValueError`。

```python
print(restrop("OK", f=2, m=1))
print(restrop("RGB", frgb=(255, 128, 0), brgb=(0, 0, 0)))
```

### 行内颜色不终止（`bool_autoreset=False`）

默认每次 `restrop` 都会在末尾补 reset，适合「一段文本单独着色」。当你要在**同一行里拼接多段不同颜色**、并由外层统一收尾时，传 `bool_autoreset=False` 让每段不自动 reset，最后自己补一个 reset：

```python
from hzgt.core import restrop, TerminalCanvas

# 红 + 绿 两段各自不收尾，拼好后交给 fit 统一补 reset
line = (restrop("红", f=1, bool_autoreset=False)
        + restrop("绿", f=2, bool_autoreset=False)
        + "默认文字")
print(TerminalCanvas.fit(line, 40))   # fit 末尾自动补 reset
```

> `TerminalCanvas.fit()` 会在末尾自动补 reset，行内拼色时通常无需手动收尾；
> 若脱离画布确实需要手动重置，请再套一次 `restrop` 或使用 `TerminalCanvas` 方法，
> 避免直接操作内部 ANSI 常量表。

> `restrop` 只用于终端展示。不要把返回值传给 `logger`，否则日志文件里会出现 ANSI 乱码；
> 日志颜色请使用 `set_log(..., console_color=True)`。

## `pic`

```python
def pic(*args) -> List[Tuple[str, str, Any]]
```

打印并返回每个实参的 `(变量名, 类型名, 值)`；变量名通过调用栈源码解析，无法解析时回退为 `str(index)`。
无参数时返回当前作用域的全部变量。

```python
a, b = 1, "x"
pic(a, b)
# [('a', 'int', 1), ('b', 'str', 'x')]
```

注意：`pic` 会向标准输出打印内容，适合调试，不适合作为长期日志手段。
