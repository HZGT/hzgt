# INI：`readini` / `saveini`

> 配置读取的推荐路径是 `.env` + [`AutoConfig`](../core/autoconfig.md)；
> 本页的 INI 读写能力仍然保留，适合已有 INI 文件的场景。

导入：

```python
from hzgt.tools import readini, saveini
```

## `readini`

```python
readini(inifile, encoding="utf-8", expand_env=False) -> dict
```

```python
from hzgt.tools import readini

cfg = readini("./config.ini")
# {"section": {"key": value}}
```

- 返回嵌套字典 `{section: {key: value}}`；
- 数字自动转换为 `int`/`float`，其余保持字符串；
- 段名、键名保持文件中的大小写（`ConfigParser` 默认键名小写）；
- 文件不存在时抛 `FileNotFoundError`；
- `expand_env=True` 时展开值中的 `${VAR}` / `%VAR%` 环境变量占位符。

敏感值建议在 INI 中写成占位符：

```ini
[MYSQL]
host = 127.0.0.1
port = 3306
user = root
passwd = ${HZGT_MYSQL_PASSWORD}
database = demo
```

```python
import os
os.environ["HZGT_MYSQL_PASSWORD"] = "******"

cfg = readini("u.ini", expand_env=True)
cfg["MYSQL"]["passwd"]   # 已替换为环境变量值
```

默认 `expand_env=False`，避免改变既有 INI 中对 `$` 字符的字面使用。

读取后：

```python
cfg = readini("u.ini", expand_env=True)
cfg["MYSQL"]["port"]      # 3306（int）
cfg["MYSQL"]["database"]  # "demo"
```

## `saveini`

```python
saveini(savename, iniconfig, section_prefix="", bool_space=True,
        encoding="utf-8") -> None
```

```python
from hzgt.tools import saveini

saveini("./out", {"section": {"key": "value"}})   # 自动补 .ini
```

- `savename` 后缀不是 `.ini` 时自动追加 `.ini`（如 `out` / `out.txt` 都会变成 `*.ini`）；
- `section_prefix`：给 section 加前缀；
- `bool_space=True` 时写成 `key = value` 带空格。

## 用 INI 建对象（保留能力）

`readini()` 的结果可以直接交给数据库 / MQTT 入口，段名大小写不敏感：

```python
from hzgt.tools import readini, Mysqlop, Pgop, Mqttop

cfg = readini("u.ini")

mysql = Mysqlop.from_dict(cfg)   # 自动取 [MYSQL]
pg = Pgop.from_dict(cfg)         # 自动取 [PGSQL] / [POSTGRES] / [PG]
mqtt = Mqttop.from_dict(cfg)     # 自动取 [MQTT]
```

需要连接时：

```python
mysql = Mysqlop.from_dict(cfg, connect=True)
pg = Pgop.from_dict(cfg, connect=True)
mqtt = Mqttop.from_dict(cfg, auto_connect=True)
```

键名兼容 `passwd` / `password`、`user` / `username`、`database` / `db`；
`port`、`protocol` 等字符串会按入口类型自动转成 `int`。

也可以显式指定段：

```python
mysql = Mysqlop.from_dict(cfg["MYSQL"], connect=True)
```

## 往返

```python
cfg = readini("config.ini")
saveini("config_copy", cfg)
```
