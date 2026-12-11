# Mqttop（MQTT）

封装 MQTT 连接、发布/订阅与消息回调，支持字典 / JSON 式配置。

`from hzgt.tools import Mqttop, MqttMessage`

基于 paho-mqtt 的封装：连接、发布、订阅、消息缓存、MQTT 5.0 属性。**优先使用字典/JSON 入口**。

---

## 1. 构造

### `Mqttop(host, port, user="", passwd="", clientid="", data_length=100, transport="tcp", protocol=3, logger=None)`

| 参数 | 类型 | 默认 | 说明 |
|---|---|---|---|
| `host` / `port` | str / int | — | Broker 地址与端口 |
| `user` / `passwd` | str | `""` | 账号密码（空表示匿名） |
| `clientid` | str | `""` | 客户端 ID；为空时自动生成 |
| `data_length` | int | `100` | 每个主题最多缓存多少条消息 |
| `transport` | str | `"tcp"` | `"tcp"` 或 `"websockets"` |
| `protocol` | int | `3` | `3`（MQTT 3.1）、`4`（3.1.1）、`5`（5.0）；其他值抛 `ValueError` |
| `logger` | Logger \| None | `None` | 不传时写入默认日志 `logs/mqtt` |

构造不会连接；`start()` / `connect()` / `from_dict(..., auto_connect=True)` 才连接。

### `from_dict(cfg, auto_connect=False)` / `from_json(text, auto_connect=False)`

```python
cli = Mqttop.from_dict({
    "host": "127.0.0.1", "port": 1883,
    "user": "", "passwd": "", "clientid": "demo",
    "data_length": 100, "transport": "tcp", "protocol": 5,
}, auto_connect=True)
```

字段别名：`username`→`user`，`password`→`passwd`，`client_id`→`clientid`；支持 `{"mqtt": {...}}` 嵌套。
`auto_connect=True` 或配置 `"connect": true` 时构造后立即 `start()`。

---

## 2. 字典 / JSON 操作入口

### `apply(spec, raise_on_error=False) -> dict`

支持的 `action`：

| action | 关键字段 | 说明 |
|---|---|---|
| `publish` / `pub` | `topic` `json` 或 `payload` `qos` `retain` `properties` `bool_log` | 发布；`json` 会自动 `json.dumps` |
| `subscribe` | `topic` `func` `use_cache` `qos` `properties` | 订阅 |
| `unsubscribe` | `topic` `properties` | 取消订阅 |
| `getdata` | `topic` `index` `bool_del` `bool_all` `as_dict` | 取缓存 |
| `clear_data` | `topic` | 清空缓存 |
| `set_will` | `topic` `payload` `qos` `retain` `properties` | 遗嘱消息 |
| `connect` / `start` | — | 连接 |
| `close` / `disconnect` | — | 断开 |

返回：

```python
{"ok": True, "action": "publish", "data": None, "count": 1, "error": None}
```

失败时 `ok=False`、`error` 为信息；默认不抛异常，`raise_on_error=True` 可恢复抛出。

### 示例

```python
cli.apply({"action": "publish", "topic": "demo/temp",
           "json": {"value": 25.5, "unit": "C"}, "qos": 1})

cli.apply({"action": "subscribe", "topic": "demo/#", "qos": 1})

data = cli.apply({"action": "getdata", "topic": "demo/temp",
                  "bool_all": True, "bool_del": True, "as_dict": True})

cli.apply({"action": "close"})
```

### `publish_json(topic, obj, qos=0, retain=False, properties=None, bool_log=True)`

```python
cli.publish_json("demo/temp", {"value": 26})
```

### `publish_message(spec)`

与 `apply({"action": "publish", **spec})` 等价，但可直接传 JSON 字符串：

```python
cli.publish_message('{"topic": "demo/temp", "json": {"value": 27}, "qos": 1}')
```

`payload` 为 dict/list 时会自动转 JSON；为字符串时原样发布。

---

## 3. 方法参考

### 3.1 连接

| 方法 | 返回 | 说明 |
|---|---|---|
| `start()` | None | 启动后台网络线程（非阻塞，重复调用幂等） |
| `connect()` | None | 同 `start()` |
| `close()` | None | 停止网络循环、断开、等待线程退出（≤1s） |
| `disconnect()` / `reconnect()` | None | 断开 / 重连 |
| `bool_con_success` | bool 属性 | 当前是否已连接 |

`start()` 后需等待连接回调；可用 `bool_con_success` 判断。

### 3.2 发布

#### `publish(topic, msg, qos=0, retain=False, properties=None, bool_log=True)`

- `msg`：字符串或 bytes，由 paho 负责编码发送；`data_length` 只限制消息缓存条数。
- `properties`：MQTT 5.0 属性字典，支持标准名与友好名（如 `UserProperty`）。
- 未连接时消息会进入 paho 队列，不会抛异常。

### 3.3 订阅

#### `subscribe(subtopic, func=None, use_cache=True, qos=0, properties=None)`

- `func=None`：消息只进入缓存，通过 `getdata()` 取。
- 自定义 `func(client, userdata, msg)`：**第三个参数是 `MqttMessage`**，可 `topic, payload, qos, retain, properties, timestamp = msg` 解包。
- `use_cache=True`：同时写入缓存。

```python
def on_msg(client, userdata, msg):
    topic, payload, qos, retain, props, ts = msg
    print(topic, payload.decode())

cli.subscribe("demo/#", func=on_msg, qos=1)
```

#### `unsubscribe(subtopic, properties=None)`

### 3.4 消息缓存

#### `getdata(topic=None, index=0, bool_del=True, bool_all=False)`

四种返回形态（保持不变）：

| 参数 | 返回 |
|---|---|
| `topic` + `bool_all=False` | 单条 `MqttMessage` |
| `topic` + `bool_all=True` | `List[MqttMessage]`；主题不存在或无缓存时返回 `None` |
| `topic=None` + `bool_all=True` | `Dict[主题, List[MqttMessage]]` |
| `topic=None` + `bool_all=False` | 抛 `ValueError` |

- `bool_del=True` 取出后从缓存删除；`False` 保留。
- 返回的是副本，修改不会影响内部缓存。
- `MqttMessage` 已从 `hzgt.tools` 导出，可直接用于类型标注或 `isinstance` 判断。

#### `clear_data(topic=None)`

清空指定主题或全部缓存。

### 3.5 遗嘱

#### `set_will(will_topic, will_msg, qos=0, retain=False, properties=None)`

需在 `start()` 之前调用。

### `MqttMessage`

```python
@dataclass
class MqttMessage:
    topic: str
    payload: bytes
    qos: int
    retain: bool
    properties: Dict[str, Any]
    raw_properties: Any = None
    timestamp: float = ...      # field(default_factory=time.time)
```

- 可索引：`msg[0]`..`msg[5]`（越界 `IndexError`）。
- 可迭代 / 解包为 6 元组。
- `len(msg) == 6`；`msg.as_tuple()` 返回 6 元组。
- `as_dict` 转换：`apply(..., {"as_dict": True})` 内部调用 `_messages_to_dict`，payload 按 UTF-8 解码。

---

## 4. 异常

| 场景 | 异常 |
|---|---|
| `protocol` 不是 3/4/5 | `ValueError` |
| `getdata` 参数不明确 | `ValueError` |
| 连接/发布失败 | paho 异常或返回码，通常不抛 |

---

## 5. 行为约定

- `protocol` 使用数值 `3/4/5`；`cli.protocol == 5` 成立。
- 自定义订阅回调的第三个参数是 `MqttMessage`；可访问 `.topic/.payload/.qos/.retain/.properties`，需要原始 paho 属性时用 `.raw_properties`。
- `getdata` 返回缓存副本，修改返回值不影响缓存。
- 重复调用 `start()` 不会新建线程。
