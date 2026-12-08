# 注册器：`Func_Register` / `Class_Register`

函数 / 类注册表：按键注册函数或类，适合插件、命令分发等场景。

导入：

```python
from hzgt.tools import Func_Register, Class_Register
```

## 构造

```python
Func_Register(*args, **kwargs)
Class_Register(registry_name, *args, **kwargs)
```

`*args` / `**kwargs` 为可选的初始条目，用法同 `dict()`，例如
`Func_Register({"ping": ping})` 或 `Func_Register(ping=ping)`。

两者都实现 `collections.abc.Mapping`（不是 `dict` 子类），可按键取值、遍历；
写入推荐用 `register()` 或装饰器。

## 示例

```python
from hzgt.tools import Func_Register, Class_Register

handlers = Func_Register()

@handlers
def ping():
    return "pong"

@handlers("alias")
def pong():
    return "ping"

handlers["ping"]          # 取函数
list(handlers.keys())     # ["ping", "alias"]
len(handlers)             # 2
isinstance(handlers, dict)  # False

classes = Class_Register("plugins")

@classes
class A:
    pass

@classes("bee")
class B:
    pass
```

## 成员

| 成员 | 说明 |
|---|---|
| `register(target)` | 手动注册；`@reg` / `@reg("name")` 均可 |
| `keys()` / `values()` / `items()` | 视图 |
| `get(key, default=None)` | 安全取值 |
| `__getitem__` / `__contains__` / `__iter__` / `__len__` | 映射协议 |
| 重复注册 | 记录 `warning` 并覆盖 |

## 注册目标校验

- `Func_Register` 只接受可调用对象；非可调用抛 `ValueError`。
- `Class_Register` 只接受可调用对象；非可调用抛 `ValueError`（不会强制检查是否为类）。
- 直接赋值 `reg[k] = v` 会绕过 `register()` 的重复注册提示，推荐使用 `register` 或装饰器。

```python
handlers.register("pong")(pong)   # 手动注册
handlers.get("missing", None)     # None
```

## 适用场景

- 命令 / 消息处理器按名称分发；
- 插件类按名称注册后由配置选择；
- 需要遍历所有已注册项但仍希望写入受控。
