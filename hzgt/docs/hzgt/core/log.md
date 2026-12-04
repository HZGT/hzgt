# 日志：`set_log`

用一个函数拿到可直接使用的 `logging.Logger`，支持控制台、文件、JSON 三种输出，
以及通过 `context_vars` / `context_providers` 声明的动态上下文字段。

导入：

```python
from hzgt.core import set_log
```

## 签名

```python
def set_log(name=None, fpath="logs", fname=None, level=2,
            console_enabled=True, console_format=None, console_color=True,
            file_enabled=True, file_format=None, json_enabled=False,
            datefmt="%Y-%m-%d %H:%M:%S",
            maxBytes=2 * 1024 * 1024, backupCount=3, encoding="utf-8",
            style="default", path_display="filename", project_root=None,
            custom_handlers=None,
            context_vars=None, context_providers=None, context_defaults=None,
            async_logging=True, async_queue_size=10000,
            async_batch_size=100, async_flush_interval=1.0,
            force_reconfigure=False, propagate=False) -> logging.Logger
```

`name` 为 `None` 时配置 root logger；`fname` 缺省时依次取 `name`、`"root"`。

## 参数

| 参数 | 默认值 | 说明 |
|---|---|---|
| `name` | `None` | logger 名称，通常用 `"hzgt.mysql"` 这类层级名；`None` 表示 root logger |
| `fpath` | `"logs"` | 日志目录；开启文件/JSON 输出时不能为空，否则抛 `ValueError` |
| `fname` | `None` | 文件名主体，缺省依次取 `name`、`"root"`；扩展名会被替换为 `.log` |
| `level` | `2`（INFO） | 支持 `0-5`、`10/20/...`、`"debug"`/`"WARNING"`、`"warn"`/`"fatal"` |
| `console_enabled` | `True` | 是否输出到控制台（`stderr`） |
| `console_format` | `None` | 自定义控制台格式；`None` 或 `""` 使用默认格式 |
| `console_color` | `True` | 控制台是否加 ANSI 颜色；仅在未设置 `NO_COLOR` 且 stderr 是终端时生效；文件与 JSON 永不带颜色 |
| `file_enabled` | `True` | 是否写文本日志 |
| `file_format` | `None` | 自定义文件格式；`None` 或 `""` 使用默认格式 |
| `json_enabled` | `False` | 是否写 JSON 日志，文件名为 `{fname}.json.log` |
| `datefmt` | `"%Y-%m-%d %H:%M:%S"` | 时间格式 |
| `maxBytes` | 2 MiB | 单文件轮转阈值 |
| `backupCount` | `3` | 轮转保留的备份数量 |
| `encoding` | `"utf-8"` | 文件编码 |
| `style` | `"default"` | 仅 `"default"` / `"loguru"`，非法值抛 `ValueError` |
| `path_display` | `"filename"` | `filename` / `relpath` / `abspath` / `module` |
| `project_root` | `None` | 仅 `relpath` 使用；为 `None` 时从当前目录向上查找 `.git` / `pyproject.toml` / `setup.py` |
| `custom_handlers` | `None` | 自定义 handler 列表，见下方“自定义 handler” |
| `context_vars` | `None` | 动态字段声明：字段名 → `ContextVar`，运行时自动注入 |
| `context_providers` | `None` | 动态字段声明：字段名 → 无参函数，每条日志调用一次 |
| `context_defaults` | `None` | 动态字段未取到值时的兜底值，缺省为空串 |
| `async_logging` | `True` | 文件与 JSON 写盘是否走后台线程 |
| `async_queue_size` | `10000` | 异步队列上限，满了丢弃最旧记录 |
| `async_batch_size` | `100` | 单次批量写入条数 |
| `async_flush_interval` | `1.0` | 批量刷盘间隔（秒），必须大于 0 |
| `force_reconfigure` | `False` | 强制按本次参数重建 handler |
| `propagate` | `False` | 是否向父 logger 传递 |

自定义格式里可以出现 logging 标准属性（`asctime`、`levelname`、`filename`、
`module`、`pathname`、`lineno`、`funcName`、`message` 等）、`relpath`，
以及通过 `context_vars` / `context_providers` 声明的动态字段。
出现未声明字段会在 `set_log` 调用时直接抛 `ValueError`，不会拖到第一条日志才报错。

## 动态字段

以 `request_id` 为例，三步名字必须完全一致：

```python
from contextvars import ContextVar

from hzgt.core import set_log

request_id = ContextVar("request_id")

logger = set_log(
    "myapp",
    console_format="%(asctime)s %(levelname)-5s [%(request_id)s] %(message)s",
    context_vars={"request_id": request_id},
    context_defaults={"request_id": "-"},
)

logger.info("before")          # ... [-] before
request_id.set("req-001")
logger.info("handle request")  # ... [req-001] handle request
```

1. **声明**：`context_vars={"request_id": request_id}` 告诉库这个字段从哪来；
2. **引用**：格式里用 `%(request_id)s` 占位；
3. **注入**：库在运行时把值写到 `LogRecord` 上，不需要自己写 `Filter`。

`ContextVar` 未设置时使用 `context_defaults`，再退回空串。也可以声明
无参函数作为取值来源（每条日志调用一次，避免放数据库查询这类重操作）：

```python
import socket

logger = set_log(
    "myapp.host",
    file_format="%(host)s | %(message)s",
    context_providers={"host": socket.gethostname},
)
```

`context_vars` 与 `context_providers` 的字段名不能重复；与 `levelname`、
`message`、`process` 等标准属性或 JSON 固定键重名会直接抛 `ValueError`。

## 重复调用

同名 logger 已经配置过时：

- **只允许 `level` 静默更新**；
- 其余参数（`fpath`、`fname`、`console_enabled`、`file_enabled`、`style` 等）
  与已生效配置不一致时，发出 `UserWarning` 并保持原配置；
- 确实要应用新配置，传 `force_reconfigure=True`，会关闭旧 handler、重装路径过滤器再按新参数重建。

```python
logger = set_log("myapp", fpath="logs", fname="app")
set_log("myapp", level="debug")            # 只改级别，无提示
set_log("myapp", fname="other")            # 发出 UserWarning，仍写 app.log

set_log("myapp", fname="other", force_reconfigure=True)  # 真正切到 other.log
```

## 默认格式

`style="default"`（文件与控制台一致，控制台额外带颜色）：

```
[2026-12-03 23:42:01] [MainThread] [app.py:42  ] [INFO   ] hello
```

`style="loguru"`：

```
2026-12-03 23:42:01 | INFO     | app.py:main:42 | hello
```

`path_display` 只影响路径部分：`filename` 显示 `app.py`，`relpath` 显示相对
`project_root` 的路径（超出根目录时回退绝对路径），`abspath` 显示完整路径，
`module` 显示去掉扩展名的模块名。

## 异步日志

默认 `async_logging=True`，文本与 JSON 写入由后台线程批量完成：

- `ERROR` / `CRITICAL` 绕过队列同步写，避免进程崩溃时丢掉最后一条错误日志；
- 队列满时丢弃最旧记录，并在首次和第 1000 次丢弃时向 `stderr` 输出提示；
- 进程退出、`handler.close()` 或 `force_reconfigure` 时会先排空队列；
  后台线程异常时会由调用线程同步兜底，不会永久阻塞。

需要更低延迟或更少 IO 时调整 `async_flush_interval`：

```python
logger = set_log("myapp.lowlatency", fpath="logs", fname="ll",
                 async_flush_interval=0.1)

logger = set_log("myapp.bulk", fpath="logs", fname="bulk",
                 async_logging=False)   # 完全同步
```

文件/JSON handler 创建失败（目录不可写、路径被文件占用等）时不会抛异常，
只发出 `UserWarning` 并跳过该输出，控制台仍然可用。

## JSON 日志

JSON 是极简扁平结构，固定基础字段之外，还会带上已声明的动态字段：

```json
{"timestamp": "2026-12-03 23:42:01", "level": "WARNING", "logger": "myapp",
 "message": "warn", "file": "app.py", "line": 42, "function": "main",
 "process": 1234, "thread": 5678, "thread_name": "MainThread",
 "exception": "", "request_id": "req-001"}
```

需要筛选字段、改名或嵌套结构时，用 `custom_handlers` 自己挂 formatter，
不要给库加参数。

## 自定义 handler

```python
import json
import logging


class JsonFormatter(logging.Formatter):
    def format(self, record):
        return json.dumps({"level": record.levelname, "msg": record.getMessage()},
                          ensure_ascii=False)


handler = logging.FileHandler("logs/custom.log", encoding="utf-8")
handler.setFormatter(JsonFormatter())
handler.setLevel(logging.INFO)

logger = set_log("myapp.custom", fpath="logs", fname="custom",
                 console_enabled=False, file_enabled=False,
                 custom_handlers=[handler])
```

`custom_handlers` 里的 `logging.FileHandler` 在 `async_logging=True` 时同样会被
异步包装，其自身的 `level` 会被继承，不会失效。

## 示例

最小用法：

```python
logger = set_log("myapp", fpath="logs", fname="app", level="debug")
logger.info("hello")
```

只打控制台：

```python
logger = set_log("myapp.console", console_enabled=True,
                 file_enabled=False, json_enabled=False, console_color=False)
```

JSON + 文件双写：

```python
logger = set_log("myapp.both", fpath="logs", fname="both",
                 json_enabled=True, file_enabled=True)
# 产出 logs/both.log 与 logs/both.json.log
```

## 多进程

`RotatingFileHandler` 的轮转不跨进程安全：多个进程同时写同一个文件时，
轮转的 `rename` 会互相冲突。多进程部署请让每个进程使用不同的 `fname`，
或使用 `WatchedFileHandler` 配合外部轮转（如 logrotate）。

## 迁移提示

旧版的 `context_fields`、`ctx_dict` 已移除。动态上下文改用
`context_vars` / `context_providers` 声明（见上方“动态字段”）；如果只是想在
单条日志里附加字段，仍可用 `custom_handlers` 挂自己的 `Filter`：

```python
import logging


class AppFilter(logging.Filter):
    def filter(self, record):
        record.app = "demo"
        return True


handler = logging.StreamHandler()
handler.addFilter(AppFilter())
handler.setFormatter(logging.Formatter("[%(levelname)s] %(app)s %(message)s"))

logger = set_log("myapp.ctx", console_enabled=False, file_enabled=False,
                 custom_handlers=[handler])
logger.info("hello")   # [INFO] demo hello
```
