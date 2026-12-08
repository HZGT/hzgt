# 文件：`bitconv` / `getfsize` / `ensure_dir` / `ensure_file` / `ensure_suffix` / `truncate_fname`

提供文件与目录的基础操作：字节数换算、确保目录/文件存在、补全后缀、按显示宽度截断文件名。

导入：

```python
from hzgt.core import (
    bitconv, getfsize, ensure_dir, ensure_file, ensure_suffix, truncate_fname,
)
```

## 函数一览

| 函数 | 签名 | 返回 |
|---|---|---|
| `bitconv` | `(fsize: int)` | `(数值, 单位, 原字节数)` |
| `getfsize` | `(filepath: str, timeout: int = 5)` | `(数值, 单位, 字节)`；本地不存在且非 URL 抛 `ValueError` |
| `ensure_dir` | `(dir_path: str \| PathLike)` | `None`；递归创建目录 |
| `ensure_file` | `(file_path: str \| PathLike)` | `None`；确保文件存在（自动建目录并以 `with open` 创建） |
| `ensure_suffix` | `(name, fname=None, suffix=".log")` | 字符串；补/换扩展名 |
| `truncate_fname` | `(filename, max_len=30, front_len=None, back_len=None, min_front=1)` | 按显示宽度截断的文件名 |

## `bitconv`

```python
bitconv(0)       # (0, 'Byte', 0)
bitconv(1024)    # (1.0, 'KB', 1024)
```

单位按 1024 进制在 `Byte/KB/MB/GB/TB/PB` 之间换算。

## `getfsize`

```python
print(getfsize("./data.bin"))            # (1.2, "MB", 1258291)
```

支持 `http/https/ftp/file` URL；远程地址通过 `HEAD` 获取 `Content-Length`，带超时参数。

## `ensure_dir`

```python
from pathlib import Path

ensure_dir("./logs/app")
ensure_dir(Path("./logs/app"))   # 也支持 Path
```

- 目录不存在时递归创建，已存在时不做任何操作；
- 路径已存在但不是目录时抛 `FileExistsError`；
- 空路径抛 `ValueError`。

## `ensure_file`

```python
from pathlib import Path

ensure_file("./logs/app/run.log")
ensure_file(Path("./logs/app/run.log"))   # 也支持 Path
```

- 自动创建父目录；
- 文件已存在时不覆盖内容；
- 目标是目录时抛 `FileExistsError`。

## `ensure_suffix`

```python
ensure_suffix("app")          # "app.log"
ensure_suffix("app.txt")      # "app.log"
ensure_suffix("app.log")      # "app.log"
```

`fname` 可单独指定文件名，`suffix` 默认 `.log`。

## `truncate_fname`

```python
print(truncate_fname("very_long_name_2026.log", 20))
```

按终端显示宽度保留首尾，中间用 `...` 连接；支持中文等宽字符，`max_len` 小于最小可显示长度时直接返回 `...`。

```python
from hzgt.core import getfsize, truncate_fname

print(getfsize("./data.bin"))
print(truncate_fname("very_long_name_2026.log", 20))
```
