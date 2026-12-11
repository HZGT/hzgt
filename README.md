# hzgt

[![PyPI](https://img.shields.io/pypi/v/hzgt.svg)](https://pypi.org/project/hzgt/)
[![Python](https://img.shields.io/badge/python-%3E%3D3.8-blue.svg)](https://pypi.org/project/hzgt/)
[![License](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)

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

`apply` 统一返回：

```python
{"ok": True, "action": "select", "data": [...], "count": 3, "error": None}
```

失败时 `ok=False`、`error` 为错误信息；默认不抛异常，传 `raise_on_error=True` 可抛出。

## 配置

配置类继承 `hzgt.core.AutoConfig`，属性名即环境变量或 `.env` 中的键名：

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

- `.env` 不存在：跳过加载，使用配置类默认值；
- 必填项（无默认值）缺失：抛出 `ValueError`；
- 已存在的真实环境变量优先于 `.env` 中的同名项。

## 主要类

完整文档见 [hzgt/docs/hzgt](hzgt/docs/hzgt/README.md)。

| 类 | 说明 | 文档 |
|---|---|---|
| `Mysqlop` | MySQL 连接与操作。支持连接、建库/建表、增删改查、批量、事务、分页、分片、join、元数据与 SQL 历史。 | [MYSQL.md](hzgt/docs/hzgt/tools/sql/mysql.md) |
| `SQLiteop` | SQLite 操作。支持建表、增删改查、批量、join、WAL、导入导出、备份与脚本执行。 | [SQLITE.md](hzgt/docs/hzgt/tools/sql/sqlite.md) |
| `Pgop` | PostgreSQL 操作。接口与 `Mysqlop` 接近，支持 schema、事务、批量、join、元数据与历史。 | [POSTGRES.md](hzgt/docs/hzgt/tools/sql/postgres.md) |
| `Mqttop` | MQTT 客户端。支持连接、发布、订阅、取消订阅、缓存读取、遗嘱消息与字典式 `apply`。 | [MQTT.md](hzgt/docs/hzgt/tools/mqtt.md) |
| `MqttMessage` | MQTT 消息对象。可索引、迭代或解包为 `(topic, payload, qos, retain, properties, timestamp)`。 | [MQTT.md](hzgt/docs/hzgt/tools/mqtt.md) |
| `Ftpserver` | FTP 服务端。支持用户配置、权限、限速、被动端口、日志与后台运行。 | [FTP.md](hzgt/docs/hzgt/tools/ftp.md) |
| `Ftpclient` | FTP 客户端。支持上传、下载、目录操作、批量传输与连接维护。 | [FTP.md](hzgt/docs/hzgt/tools/ftp.md) |
| `Smtpop` | SMTP 邮件。支持收件人、抄送、附件、HTML 正文与登录发送。 | [SMTP.md](hzgt/docs/hzgt/tools/smtp.md) |
| `AutoConfig` | 基于类型注解读取环境变量 / `.env`，支持基础类型、容器、`Optional`、`Union` 与嵌套配置。 | [autoconfig.md](hzgt/docs/hzgt/core/autoconfig.md) |
| `ConditionalDefault` | 为环境变量提供条件默认值。 | [autoconfig.md](hzgt/docs/hzgt/core/autoconfig.md) |
| `Func_Register` | 函数注册器，支持 `@reg` 与 `@reg("name")`。 | [REGISTER.md](hzgt/docs/hzgt/tools/register.md) |
| `Class_Register` | 类注册器，按名称登记与获取类。 | [REGISTER.md](hzgt/docs/hzgt/tools/register.md) |

数据库类的常用方法包括 `connect`、`close`、`execute`、`executemany`、`select`、`insert`、`update`、`delete`、`batch_insert`、`upsert`、`join`、`create_table`、`drop_table`、`paginate`、`get_tables`、`get_columns`，以及 `from_dict`、`from_json`、`open`、`apply`。

## 主要函数

| 函数 | 说明 | 文档 |
|---|---|---|
| `set_log` | 创建日志器，支持控制台、文件、JSON、异步、轮转与自定义 handler。 | [log.md](hzgt/docs/hzgt/core/log.md) |
| `getip` | 获取本机 IPv4/IPv6 地址，可返回列表、字典或字符串。 | [ipss.md](hzgt/docs/hzgt/core/ipss.md) |
| `get_server_urls` | 根据地址与端口生成可访问的服务 URL 列表。 | [ipss.md](hzgt/docs/hzgt/core/ipss.md) |
| `restrop` | 为终端字符串添加 ANSI 颜色与样式。 | [strop.md](hzgt/docs/hzgt/core/strop.md) |
| `pic` | 打印变量名、类型与值，便于调试。 | [strop.md](hzgt/docs/hzgt/core/strop.md) |
| `file_server` | 在指定目录启动静态文件服务，返回服务对象与访问 URL。 | [FileServer.md](hzgt/docs/hzgt/tools/fileserver.md) |
| `readini` / `saveini` | 读写 INI 文件，返回嵌套字典。 | [INI.md](hzgt/docs/hzgt/tools/ini.md) |
| `convert_value` | 按目标类型转换环境变量/配置值，支持容器、联合类型与嵌套配置。 | [autoconfig.md](hzgt/docs/hzgt/core/autoconfig.md) |
| `load_env` / `read_env` | 加载 `.env` 并读取环境变量原始值。 | [autoconfig.md](hzgt/docs/hzgt/core/autoconfig.md) |
| `bitconv` | 字节数转换为易读单位。 | [fileop.md](hzgt/docs/hzgt/core/fileop.md) |
| `getfsize` | 获取文件或目录大小。 | [fileop.md](hzgt/docs/hzgt/core/fileop.md) |
| `ensure_dir` | 确保目录存在，递归创建。 | [fileop.md](hzgt/docs/hzgt/core/fileop.md) |
| `ensure_file` | 确保文件存在，自动创建父目录。 | [fileop.md](hzgt/docs/hzgt/core/fileop.md) |
| `ensure_suffix` | 确保文件名带有指定后缀。 | [fileop.md](hzgt/docs/hzgt/core/fileop.md) |
| `truncate_fname` | 按长度截断文件名并保留后缀。 | [fileop.md](hzgt/docs/hzgt/core/fileop.md) |
| `run_cmd` | 逐行执行命令并返回输出生成器。 | [sysutils.md](hzgt/docs/hzgt/core/sysutils.md) |
| `is_admin` | 判断当前进程是否具有管理员权限。 | [sysutils.md](hzgt/docs/hzgt/core/sysutils.md) |
| `gettime` | 装饰器：记录函数耗时。 | [Decorator.md](hzgt/docs/hzgt/core/decorator.md) |
| `vargs` | 装饰器：校验函数参数取值。 | [Decorator.md](hzgt/docs/hzgt/core/decorator.md) |
| `dual_support` | 装饰器：同时支持 `@decorator` 与 `@decorator()` 写法。 | [Decorator.md](hzgt/docs/hzgt/core/decorator.md) |

## 异常

`hzgt.exceptions` 提供统一异常体系：

- `HzgtError`：所有库异常的基类；
- `SQLExecutionError`：SQL 执行失败；
- `CommandError`：命令执行失败；
- `FtpError`：FTP 操作失败；
- `MqttError`：MQTT 操作失败。

## 相关链接

- [PyPI](https://pypi.org/project/hzgt/)：安装与版本
- [完整文档](hzgt/docs/hzgt/README.md)
- [问题反馈](https://github.com/HZGT/hzgt/issues)
- [PYPI.md](PYPI.md)：发布到 PyPI 的简介文档

## 许可证

MIT License。
