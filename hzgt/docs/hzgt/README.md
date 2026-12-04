# hzgt 文档

`hzgt` 是一个 Python 工具库，用一致、可组合的接口封装数据库、MQTT、FTP、邮件、文件服务、INI 与常见基础能力。数据库与 MQTT 提供字典 / JSON 式入口，适合快速完成连接、查询与消息收发。

## 安装

```bash
pip install hzgt
```

按需安装可选能力：

```bash
pip install "hzgt[mysql]"  # PyMySQL + cryptography
pip install "hzgt[pg]"     # psycopg v3
pip install "hzgt[pg2]"    # psycopg2
pip install "hzgt[mqtt]"   # paho-mqtt
pip install "hzgt[ftp]"    # pyftpdlib
pip install "hzgt[all]"    # 一次装齐
```

本地开发：

```bash
pip install -e .
```

## 快速开始

```python
from hzgt.tools import Mysqlop, SQLiteop, Pgop, Mqttop

# MySQL：构造、连接、查询
db = Mysqlop.from_dict({
    "host": "127.0.0.1", "port": 3306,
    "user": "root", "passwd": "123456", "database": "demo",
}, connect=True)
rows = db.apply({"action": "select", "table": "users",
                 "conditions": {"age": {"$gt": 18}}, "limit": 10})

# PostgreSQL：驱动按需加载
pg = Pgop.open({"host": "127.0.0.1", "port": 5432,
                "user": "postgres", "passwd": "123456", "database": "demo"})
pg.apply({"action": "insert", "table": "users",
          "record": {"name": "张三", "age": 20}, "return_id": True})

# SQLite：一个 JSON 字符串即可建表与写入
lite = SQLiteop.from_json('{"db_name": "demo.db"}')
lite.apply({"action": "create_table", "table": "user",
            "columns": {"id": "INTEGER PRIMARY KEY", "name": "TEXT"}})
lite.apply({"action": "insert", "table": "user",
            "record": {"id": 1, "name": "张三"}})

# MQTT：构造、自动连接、发布 JSON
cli = Mqttop.from_dict({"host": "127.0.0.1", "port": 1883,
                        "clientid": "demo"}, auto_connect=True)
cli.publish_json("demo/temp", {"value": 25.5})
```

所有 `apply` 调用返回同一结构：

```python
{"ok": True, "action": "select", "data": [...], "count": 3, "error": None}
```

失败时 `ok=False`、`error` 为错误信息；默认不抛异常，传 `raise_on_error=True` 可抛出。

## 配置

配置类继承 `hzgt.core.AutoConfig`，属性名即 `.env` 中的键名：

```python
from hzgt.core import AutoConfig
from hzgt.tools import Mysqlop

class AppConfig(AutoConfig):
    MYSQL_HOST: str = "127.0.0.1"
    MYSQL_PORT: int = 3306
    MYSQL_USER: str = "root"
    MYSQL_PASSWD: str = ""
    MYSQL_DATABASE: str = ""

cfg = AppConfig(envpath=".env")
mysql = Mysqlop(host=cfg.MYSQL_HOST, port=cfg.MYSQL_PORT,
                user=cfg.MYSQL_USER, passwd=cfg.MYSQL_PASSWD,
                database=cfg.MYSQL_DATABASE)
```

- 未安装 `python-dotenv`：跳过 `.env` 加载，仍可读取真实环境变量；
- `.env` 不存在：跳过加载，使用配置类默认值；
- 必填项（无默认值）缺失：抛出 `ValueError`；
- 已存在的真实环境变量优先于 `.env` 中的同名项。

详见 [core/autoconfig.md](./core/autoconfig.md)。

## 模块索引

### 数据库

| 文档 | 内容 |
|---|---|
| [tools/SQL/MYSQL.md](./tools/SQL/MYSQL.md) | `Mysqlop`：连接池、增删改查、事务、分页/分片、历史记录、字典入口 |
| [tools/SQL/SQLITE.md](./tools/SQL/SQLITE.md) | `SQLiteop`：建表、增删改查、upsert、分页、事务、CSV、历史、字典入口 |
| [tools/SQL/POSTGRES.md](./tools/SQL/POSTGRES.md) | `Pgop`：驱动按需加载、增删改查、upsert、分页、事务、历史、字典入口 |
| [tools/SQL/sqlhistory.md](./tools/SQL/sqlhistory.md) | `SQLHistoryRecord` / `SQLHistory`：记录、查询、统计、导入导出 |

### 网络与服务

| 文档 | 内容 |
|---|---|
| [tools/MQTT.md](./tools/MQTT.md) | `Mqttop`：连接、发布/订阅、消息缓存、字典入口 |
| [tools/FTP.md](./tools/FTP.md) | `Ftpserver` / `Ftpclient`：用户、限速、上传下载、目录操作 |
| [tools/FileServer.md](./tools/FileServer.md) | `file_server`：共享目录、上传、HTTPS、返回 `(httpd, urls)` |
| [tools/SMTP.md](./tools/SMTP.md) | `Smtpop`：登录、收件人/附件、`send` / `send_mail` |

### 基础与工具

| 文档 | 内容 |
|---|---|
| [core/CONST.md](./core/CONST.md) | 平台/用户/版本/编码常量与动态取值函数 |
| [core/Decorator.md](./core/Decorator.md) | `gettime` / `vargs` / `dual_support` |
| [core/autoconfig.md](./core/autoconfig.md) | `AutoConfig` / `ConditionalDefault` 环境变量与 `.env` 配置 |
| [core/sysutils.md](./core/sysutils.md) | `is_admin` / `run_cmd` |
| [core/fileop.md](./core/fileop.md) | `bitconv` / `getfsize` / `ensure_file` / `ensure_suffix` / `truncate_fname` |
| [core/ipss.md](./core/ipss.md) | `getip` / `get_server_urls` / 缓存 |
| [core/log.md](./core/log.md) | `set_log`：控制台/文件/JSON/异步日志、动态字段与颜色边界 |
| [core/strop.md](./core/strop.md) | `pic` / `restrop` |
| [core/Terminal.md](./core/Terminal.md) | `TerminalCanvas`：ANSI 终端画布（光标定位 / 清屏 / 双缓冲渲染） |
| [core/cmdline.md](./core/cmdline.md) | `hzgt ftps` / `hzgt fs` / `hzgt docs` / `hzgt ips` 命令行 |
| [tools/INI.md](./tools/INI.md) | `readini` / `saveini`：嵌套字典与 INI 互转 |
| [tools/REGISTER.md](./tools/REGISTER.md) | `Func_Register` / `Class_Register`：只读映射式注册器 |

## 通用约定

### 导入路径

```python
from hzgt.tools import Mysqlop, SQLiteop, Pgop, Mqttop, Ftpserver, Ftpclient
from hzgt.tools import file_server, Smtpop, readini, saveini, Func_Register, Class_Register
from hzgt.core import set_log, restrop, pic, getip, gettime, vargs, AutoConfig, TerminalCanvas
from hzgt.exceptions import SQLExecutionError, CommandError, FtpError, MqttError
```

### 返回值与异常

- 数据库 / MQTT 的 `apply` 返回统一字典，默认不抛异常（除非 `raise_on_error=True`）。
- 直接调用底层方法时：
  - SQL 连接/执行失败 → `SQLExecutionError`（同时是 `RuntimeError`）；
  - 命令非零返回码 → `CommandError`（同时是 `RuntimeError`）；
  - FTP → `FtpError`（同时是 `RuntimeError`）；
  - 参数不合法 → `ValueError`，索引越界 → `IndexError`。
- 既可按具体异常类型捕获，也可统一捕获 `RuntimeError`。

### 字典 / JSON / INI 入参

- 入参可以是 `dict`，也可以是 JSON 字符串（`bytes` 也可）。
- 配置支持平铺，也支持嵌套在 `{"mysql": {...}}`、`{"sqlite": {...}}`、
  `{"postgres": {...}}`/`{"pg": {...}}`/`{"pgsql": {...}}`、`{"mqtt": {...}}` 下；
  段名大小写不敏感。
- `action` 也可写成 `operation`。
- `readini()` 的结果可直接传入 `from_dict()`，见 [tools/INI.md](./tools/INI.md)。

### 日志颜色

- `restrop()` 只用于终端展示，不要传给 `logger`。
- 日志的彩色输出由 `set_log(..., console_color=True)` 在控制台 handler 内完成；
  文件与 JSON handler 始终是纯文本。详见 [core/log.md](./core/log.md)。
