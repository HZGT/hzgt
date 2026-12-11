# 配置：`AutoConfig` / `ConditionalDefault`

用类型注解声明配置项，从环境变量和 `.env` 读取并自动转换类型；
`ConditionalDefault` 提供按条件生效的默认值。

导入：

```python
from hzgt.core import AutoConfig, ConditionalDefault
```

环境读取与类型转换也可以单独复用（实现分别位于 `hzgt/config/env.py` 和
`hzgt/config/convert.py`，从 `hzgt.config` 直接导入）：

```python
from hzgt.config import load_env, read_env, convert_value

load_env(".env")                       # 加载 .env（默认读取主脚本所在目录）
raw = read_env("TIMEOUT")              # 读取环境变量原始字符串，可能为 None
timeout = convert_value(raw, int)      # 按目标类型转换
hosts = convert_value("a,b", list[str])  # ["a", "b"]
```

## `AutoConfig`

```python
AutoConfig(envpath=None, env_override=True, **kwargs)
```

子类用类型注解声明配置项，实例化时按「环境变量 > 关键字参数 > 默认值」读取并自动转换类型
（`env_override=False` 时完全不读环境变量，改为「关键字参数 > 默认值」）。属性名必须与环境变量 /
`.env` 中的键名完全一致（区分大小写）。

```python
from hzgt.core import AutoConfig
from typing import List

class Config(AutoConfig):
    API_KEY: str
    BASE_URL: str = "https://api.example.com"
    TIMEOUT: int = 30
    HOSTS: List[str] = []

cfg = Config(API_KEY="demo", BASE_URL="http://localhost:8000")
print(cfg.API_KEY, cfg.TIMEOUT)
```

| 参数 | 说明 |
|---|---|
| `envpath` | `.env` 文件路径；默认取主脚本（`sys.argv[0]`）所在目录下的 `.env` |
| `env_override` | 为 `True`（默认）时环境变量优先于关键字参数；为 `False` 时忽略环境变量，只使用关键字参数和默认值 |
| `**kwargs` | 直接传入的配置值 |

支持类型：`str/int/float/bool/List/Dict/Set/Tuple/Union/Optional/嵌套 AutoConfig`、JSON 值，
以及 `int | None` 这类 PEP 604 联合类型。

布尔真值：`true/t/yes/y/1/on`；假值：`false/f/no/n/0/off`。

```python
import os
os.environ["TIMEOUT"] = "60"

class Config(AutoConfig):
    TIMEOUT: int = 30

Config().TIMEOUT                               # 60
Config(TIMEOUT=90).TIMEOUT                     # 60（默认 env_override=True，环境变量优先）
Config(TIMEOUT=90, env_override=False).TIMEOUT # 90（关键字参数优先）
```

### 字典语义（`**cfg` 与 `cfg["键"]`）

`AutoConfig` 实例是只读 `Mapping`：键名就是配置项名（与属性名一致、区分大小写），
取到的值**已按注解完成类型转换**，因此可以直接展开为关键字参数或传给 `from_dict`。

```python
from hzgt.core import AutoConfig
from hzgt.tools import Mysqlop

class MySQLConfig(AutoConfig):
    host: str
    port: int
    user: str
    passwd: str
    database: str = ""

cfg = MySQLConfig(host="127.0.0.1", port="3306", user="root", passwd="secret")

type(cfg["port"])        # int，已从环境变量/参数里的 "3306" 转换
Mysqlop(**cfg)           # 等价于 Mysqlop(host=..., port=3306, ...)
Mysqlop.from_dict(cfg)   # from_dict / from_json / open / apply 也接受 Mapping
```

`Mapping` 协议与视图方法均可用：

```python
list(cfg.keys())         # ['host', 'port', 'user', 'passwd', 'database']
"port" in cfg            # True
len(cfg)                 # 5
dict(cfg.items())
list(cfg.values())
for key in cfg: ...      # 按配置项声明顺序迭代键
cfg.get("port")          # 与 cfg["port"] 相同
cfg.get("missing", 0)    # 缺失键返回默认值
```

只读：不支持 `cfg["port"] = 3307`。

#### 缺失键

采用标准异常：`cfg["KEY"]` 抛 `KeyError`，`cfg.KEY` 抛 `AttributeError`，
异常消息都包含缺失的键名；`get` 仍按字典语义返回默认值：

```python
cfg["NOT_EXIST"]         # KeyError: 配置项 'NOT_EXIST' 不存在
cfg.NOT_EXIST            # AttributeError: 配置项 'NOT_EXIST' 不存在
cfg["HOST"]              # 键名区分大小写，与声明的 host 不一致，同样视为缺失键
cfg.get("NOT_EXIST")     # None
```

### 嵌套配置

子配置的形态由字段注解决定：

| 子字段注解 | `cfg["子键"]` 的类型 | 类型转换 | `**` / `["键"]` / 属性访问 |
|---|---|---|---|
| `AutoConfig` 子类 | 该子类实例 | 按子类注解读取并转换 | 与顶层完全一致 |
| `dict` / `Dict[K, V]` | 普通 `dict` | 仅按 `Dict` 声明的键值类型转换 | `**`、`["键"]` 可用，无属性访问 |

```python
class MySQLConfig(AutoConfig):
    host: str
    port: int

class AppConfig(AutoConfig):
    MYSQL: MySQLConfig

cfg = AppConfig(MYSQL={"host": "127.0.0.1", "port": "3306"})

type(cfg["MYSQL"]).__name__   # MySQLConfig（已按子类注解转换）
cfg["MYSQL"].port             # 3306（int）
cfg["MYSQL"]["port"]          # 3306
Mysqlop(**cfg["MYSQL"])
Mysqlop.from_dict(cfg["MYSQL"])
```

`.env` 中的嵌套值写成 JSON 字符串，同样会构造为子配置对象：

```dotenv
MYSQL='{"host": "127.0.0.1", "port": "3306"}'
```

多层嵌套递归生效，每层都注解为 `AutoConfig` 子类即可；缺失键在任意层仍是
`cfg[...]` 抛 `KeyError`、属性访问抛 `AttributeError`，消息包含键名。

子配置的键名必须与子类字段名一致（区分大小写）。`readini()` 读出的 `[MYSQL]`
段字典也可以直接传给注解为 `AutoConfig` 子类的字段。若子字段注解为普通
`dict`，则保持原始值、不按子类字段做类型转换，也没有 `.host` 这类属性访问。

### `.env` 行为

- `.env` 由 `python-dotenv` 读取（已作为基础依赖随包安装）；
- `.env` 不存在时跳过加载，使用关键字参数或类默认值；
- 已存在的真实环境变量优先于 `.env` 中的同名项（`load_dotenv` 默认不覆盖）；
- 无默认值且未提供值的属性会抛出 `ValueError`。

```python
class Required(AutoConfig):
    API_KEY: str

Required(envpath=".env")   # .env 中没有 API_KEY 时：
                           # ValueError: 属性 'API_KEY' 未设置且没有默认值
```

`.env` 中的键名即属性名，例如：

```dotenv
MYSQL_HOST='127.0.0.1'
MYSQL_PORT='3306'
MYSQL_PASSWD='your-password'
```

真实 `.env` 应加入 `.gitignore`；仓库提供 `.env.example` 作为占位模板。

## `ConditionalDefault`

```python
ConditionalDefault(*conditions)
```

值对象。每个参数是一个 `(条件, 默认值)` 元组：

- `条件` 可以是具体值（与原始值相等时命中），也可以是 `callable(原始值) -> bool`；
- `默认值` 可以是静态值或可调用对象。

```python
from hzgt.core import ConditionalDefault

timeout = ConditionalDefault(
    ("0", 30),                      # 原始值为 "0" 时用 30
    (lambda env: env == "", 60),    # 原始值为空串时用 60
)
timeout.get_value("0")    # 30
timeout.get_value("120")  # "120"（没有命中条件，返回原值）
```

求值失败抛 `ValueError`（保留原始异常链）。

与 `AutoConfig` 组合：

```python
class Config(AutoConfig):
    TIMEOUT: int = ConditionalDefault((None, 30), ("", 60))
```
