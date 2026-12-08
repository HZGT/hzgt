# 系统：`is_admin` / `run_cmd`

`is_admin` 判断当前进程是否有管理员 / root 权限；`run_cmd` 逐行执行系统命令并返回输出。

导入：

```python
from hzgt.core import is_admin, run_cmd
```

## `is_admin`

```python
def is_admin() -> bool
```

Windows 下检查管理员权限；其它平台检查 `geteuid() == 0`。

```python
if not is_admin():
    print("需要管理员权限")
```

## `run_cmd`

```python
def run_cmd(_cmd, encoding=None, errors='replace', timeout=None,
            merge_stderr=True, check=True) -> Generator[str]
```

逐行 yield 输出（不含换行）。

| 参数 | 说明 |
|---|---|
| `_cmd` | 字符串或参数列表；Windows 内部命令自动加 `cmd /c` |
| `encoding` | 输出编码，默认系统编码 |
| `errors` | 解码错误策略，默认 `replace` |
| `merge_stderr` | `True` 合并到 stdout；`False` 单独收集并附加到异常消息 |
| `timeout` | 秒；超时抛 `TimeoutError`（已输出行仍会 yield） |
| `check` | 非零返回码抛 `RuntimeError` |

```python
from hzgt.core import run_cmd

for line in run_cmd(["python", "-c", "print('hi')"], merge_stderr=False):
    print(line)

try:
    list(run_cmd("exit 3"))
except RuntimeError as e:
    print("failed:", e)
```

Windows 常见内部命令（`dir`、`copy`、`del` 等）会通过 `cmd /c` 执行；外部程序直接按参数列表执行，避免 shell 注入。
