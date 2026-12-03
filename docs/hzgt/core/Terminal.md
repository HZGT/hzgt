# 终端画布：`TerminalCanvas`

导入：

```python
from hzgt.core import TerminalCanvas          # 直接导入（hzgt.core 顶层已导出）
# 或
from hzgt.core.Terminal import TerminalCanvas
```

`TerminalCanvas` 在终端任意位置刷新文本，适合做面板 / 状态屏 / 轻量 TUI。
ANSI 相关代码统一走两条路线，不在类里硬编码转义字面量：

- **颜色 / 显示样式**（粗体、反色、前景背景色、RGB）→ [`restrop`](./strop.md)
- **控制序列**（光标定位、清屏、清行、光标显隐、备用屏幕、窗口标题）→ 由 `Terminal` 模块的私有 `_xxx_seq()` 集中封装，对外只暴露语义方法（如 `set_title()`）；底层消费 [`CONST.ANSI`](./CONST.md)，调用方无需也不应直接下标 `ANSI`

## 设计要点

1. 构造即初始化终端环境（`auto_init=True` 时）：Windows 自动开启 VT 转义 + 切 UTF-8 代码页；stdout 被 IDE/管道抓走时尝试重绑到真实控制台。
2. 所有「绘制」只进内存缓冲，由 `render()` 一次性 `write + flush`，避免闪烁。
3. `write_raw()` 是唯一「立即输出」的低层方法；设置窗口标题请用语义方法 `set_title()`（立即输出、不走缓冲）。
4. 非 TTY 环境下绘制方法为空操作（不抛异常），可放心在管道 / 日志里调用。

## 构造

```python
TerminalCanvas(stream=None, hide_cursor=True, alt_screen=False, auto_init=True)
```

| 参数 | 说明 |
|---|---|
| `stream` | 输出流，默认 `sys.stdout` |
| `hide_cursor` | `with` 进入时隐藏光标，退出时恢复 |
| `alt_screen` | 使用备用屏幕，`with` 退出时恢复原屏幕 |
| `auto_init` | 构造时自动调用 `init_environment()` |

## 方法

### 环境

| 方法 | 说明 |
|---|---|
| `TerminalCanvas.init_environment()` | 静态：重绑控制台 + 开启 Windows ANSI |
| `TerminalCanvas.diagnose()` | 静态：打印 Python 版本、isatty、VT 模式、代码页等诊断 |
| `cv.is_tty` | 属性：输出流是否真实终端 |
| `cv.size()` | 返回 `(rows, cols)` |

### 文本工具（静态）

| 方法 | 说明 |
|---|---|
| `TerminalCanvas.display_width(text)` | 显示宽度：中文/全角=2，ANSI 序列=0 |
| `TerminalCanvas.fit(text, width)` | 按显示宽度截断 + 补空格，末尾自动补 reset，防折行/残留/泄色 |

### 上下文

```python
with TerminalCanvas(alt_screen=True) as cv:
    ...  # 进入备用屏幕、隐藏光标；退出时自动恢复
```

### 绘图（进缓冲，需 `render()` 刷出）

| 方法 | 说明 |
|---|---|
| `cv.put(row, col, text, clear_line=True)` | 在 `(row, col)` 写文本，1-based |
| `cv.put_row(row, text, clear_line=True)` | 从行首整行写 |
| `cv.put_center(row, text)` | 水平居中（不清行，先 `clear_row` 再用） |
| `cv.put_right(row, text)` | 右对齐（不清行，先 `clear_row` 再用） |
| `cv.hline(row, char="─", clear_line=True)` | 整行画横线 |
| `cv.box(row, col, height, width, title="")` | 画矩形框，可带标题 |

### 光标 / 清屏（进缓冲）

| 方法 | 说明 |
|---|---|
| `cv.move_to(row, col)` | 光标移到 `(row, col)` |
| `cv.save_cursor()` / `cv.restore_cursor()` | 保存 / 恢复光标位置 |
| `cv.clear()` | 清整屏并归位光标 |
| `cv.clear_row(row)` | 清除指定行 |
| `cv.clear_rows(start, end)` | 清除连续多行 `[start, end]`，闭区间 |

### 输出

| 方法 | 说明 |
|---|---|
| `cv.write_raw(text)` | 立即输出（不走缓冲）的低层方法，用于调试或自定义 OSC |
| `cv.set_title(title)` | 设置终端窗口标题（OSC 0），立即输出；标题可含 `{`/`}`/`:` |
| `cv.render()` | 把缓冲区一次性刷到终端 |

## 最小示例

在系统终端（Windows Terminal / PowerShell / cmd / macOS Terminal）里运行，不要在 IDE 的 Run/Output 窗口跑：

```python
from hzgt.core import TerminalCanvas, restrop

cv = TerminalCanvas(alt_screen=True, hide_cursor=True)
with cv:
    if not cv.is_tty:
        print("请在系统终端中运行")
    else:
        cv.clear()
        cv.put_row(1, restrop(" 状态面板 ", m=7))              # 反色标题（颜色走 restrop）
        cv.put(3, 2, restrop("Online", f=2, m=1))              # 粗体绿字
        cv.put(3, 12, "CPU 42%  MEM 1.2G")
        cv.hline(5, "─")
        cv.put_right(5, " q 退出 ")
        cv.render()
        # 真实程序里这里进入刷新循环，Ctrl+C 退出
```

## 运行 Demo

安装后通过命令行运行：

```bash
hzgt demos terminal              # 面板 Demo（Ctrl+C 退出）
hzgt demos terminal --diagnose   # 只看环境诊断
```

Demo 里演示了 `bool_autoreset=False` 的行内拼色：状态词彩色但不自动收尾，由 `fit()` 末尾统一补 reset。

## 注意

- 仅用于终端展示；返回值不要传给 `logger`（会写入 ANSI 乱码）。
- 非 TTY（IDE 输出、管道重定向）下绘制为空操作，程序会走降级提示，不会报错。
- Windows 下构造时会自动开启 VT 处理，无需手动 `os.system("")` 之类的操作。
