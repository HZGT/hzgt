# INI：`readini` / `saveini` / `IniDict`

读写 INI 文件并转换为嵌套字典，可选展开环境变量、保留注释。

> 配置读取的推荐路径是 `.env` + [`AutoConfig`](../core/autoconfig.md)；
> 本页的 INI 读写能力仍然保留，适合已有 INI 文件的场景。

导入：

```python
from hzgt.tools import IniDict, readini, saveini
```

## `readini`

```python
readini(inifile, encoding="utf-8", expand_env=False, keep_comments=True) -> dict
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
- `expand_env=True` 时展开值中的 `${VAR}` / `%VAR%` 环境变量占位符；
- 默认保留注释并返回 `IniDict`；`keep_comments=False` 时返回普通字典并丢弃注释。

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

- `savename` 后缀不是 `.ini` 时替换为 `.ini`（如 `out` / `out.txt` 都会变成 `out.ini`）；
- 父目录不存在时自动创建（复用 `core.fileop.ensure_file`）；
- `section_prefix`：给 section 加前缀；
- `bool_space=True` 时写成 `key = value` 带空格；
- 传入 `IniDict` 时，会把它 `comments` 里记录的注释一并写回；
- 注释行没有 `#` / `;` 前缀时自动补 `# `，支持多行字符串。

## 注释：`IniDict`

`IniDict` 是带 `comments` 属性的 `dict`，用于在读写 ini 时携带注释。

### 读取注释

```python
cfg = readini("config.ini", keep_comments=True)

cfg.comments["MYSQL"]            # [MYSQL] 节前面的注释
cfg["MYSQL"].comments["host"]    # host = ... 这一行前面的注释
cfg["MYSQL"].comments[""]        # [MYSQL] 节末尾、下一个节之前的注释

saveini("config_copy", cfg)      # 注释随数据一起写回
```

### 写入注释（手工构造）

```python
from hzgt.tools import IniDict, saveini

cfg = IniDict()

cfg["MYSQL"] = IniDict({"host": "127.0.0.1", "port": 3306})
cfg.comments["MYSQL"] = ["MySQL 配置", "; 生产环境请改密码"]
cfg["MYSQL"].comments["host"] = "数据库地址"
cfg["MYSQL"].comments[""] = "MYSQL 节结束"

cfg["LOG"] = IniDict({"level": "INFO"})
cfg.comments["LOG"] = "# 日志配置"

saveini("demo", cfg)
```

生成的文件：

```ini
# MySQL 配置
; 生产环境请改密码
[MYSQL]
# 数据库地址
host = 127.0.0.1
port = 3306
# MYSQL 节结束

# 日志配置
[LOG]
level = INFO
```

注释的写法：

- 一行不带 `#` / `;` 前缀时，保存时自动补 `# `（如 `"数据库地址"` → `# 数据库地址`）；
- 已经带 `#` 或 `;` 的行原样保留，不会重复加前缀；
- 单个键的注释可以写成字符串或字符串列表，两种等价；
- 把某个键的注释设为 `[]` 或删除该键，就不再写这段注释。

多行注释有两种写法，效果相同：

```python
cfg.comments["MYSQL"] = ["MySQL 配置", "生产环境请改密码"]   # 列表：每个元素一行
cfg.comments["MYSQL"] = "MySQL 配置\n生产环境请改密码"        # 字符串：按换行拆成多行
```

生成的都是：

```ini
# MySQL 配置
# 生产环境请改密码
[MYSQL]
```

空行会被忽略，不会写成空的注释行。

`comments` 的约定：

- 键是当前层的键名（子节名也一样），值是要写在该键/子节前面的注释；
- 空字符串 `""` 表示该层末尾的注释，写在最后一个键之后；
- 空行是注释归属的分界：`""` 的末尾注释之后自动空一行，再接下一节的注释；
- 只有 `IniDict`（及其嵌套子节）才带 `comments`，普通 `dict` 保存时不写注释。

### 与 `**` 解包兼容

`IniDict` 继承自 `dict`，`**` 解包、`dict()`、`for k, v in ...` 都与普通字典一致，
注释只是附加属性，不参与取值：

```python
cfg = readini("config.ini", keep_comments=True)

Mysqlop(**cfg["MYSQL"])   # 直接解包，注释被忽略
dict(**cfg["MYSQL"])      # {"host": ..., "port": ...}
```

解包出来的是普通键值，注释不会跟着传进去；注释只在 `saveini` 写文件时使用。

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
cfg = readini("config.ini", keep_comments=True)
saveini("config_copy", cfg)   # 值、节结构与注释一起往返
```
