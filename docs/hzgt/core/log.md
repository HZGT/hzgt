# 日志：`set_log`

用一个函数拿到可直接使用的 `logging.Logger`，支持控制台、文件、JSON 三种输出。
它只做“快速可用的默认日志器”，不做上下文字段聚合、采样等框架级功能。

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
| `async_logging` | `True` | 文件与 JSON 写盘是否走后台线程 |
| `async_queue_size` | `10000` | 异步队列上限，满了丢弃最旧记录 |
| `async_batch_size` | `100` | 单次批量写入条数 |
| `async_flush_interval` | `1.0` | 批量刷盘间隔（秒），必须大于 0 |
| `force_reconfigure` | `False` | 强制按本次参数重建 handler |
| `propagate` | `False` | 是否向父 logger 传递 |

自定义格式里只能出现 logging 标准属性（`asctime`、`levelname`、`filename`、
`module`、`pathname`、`lineno`、`funcName`、`message` 等）以及 `relpath`。
出现未知字段会在 `set_log` 调用时直接抛 `ValueError`，不会拖到第一条日志才报错。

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

JSON 是极简扁平结构，只含固定基础字段：

```json
{"timestamp": "2026-12-03 23:42:01", "level": "WARNING", "logger": "myapp",
 "message": "warn", "file": "app.py", "line": 42, "function": "main",
 "process": 1234, "thread": 5678, "thread_name": "MainThread", "exception": ""}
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

旧版文档中的 `context_fields`、`context_vars`、`context_providers`、
`ctx_dict` 已移除。需要固定字段或请求上下文时，用 `custom_handlers` 挂一个
自己的 `Filter`，在 `filter()` 里往 `record` 上写属性，再在 formatter 中引用：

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
