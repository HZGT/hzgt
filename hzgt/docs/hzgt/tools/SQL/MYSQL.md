# Mysqlop（MySQL）

`from hzgt.tools import Mysqlop`

封装 pymysql 的连接池、重试、事务、SQL 构建、历史记录与库表管理。**优先使用字典/JSON 入口**；也可以直接调用底层方法。

---

## 1. 构造与连接

### `Mysqlop(...)`

```python
Mysqlop(host, port, user, passwd, database=None, charset="utf8mb4", logger=None,
        autoreconnect=True, reconnect_retries=3, pool_size=5,
        enable_history=True, history_max_records=100,
        history_auto_save=False, history_save_path=None)
```

| 参数 | 类型 | 默认 | 说明 |
|---|---|---|---|
| `host` / `port` | str / int | — | MySQL 地址与端口 |
| `user` / `passwd` | str | — | 账号密码 |
| `database` | str \| None | `None` | 初始库；之后可用 `select_db()` |
| `charset` | str | `"utf8mb4"` | 连接字符集 |
| `logger` | Logger \| None | `None` | 不传则内部 `set_log("hzgt.mysql", logs/mysql)` |
| `autoreconnect` | bool | `True` | 连接类错误自动重连 1 次 |
| `reconnect_retries` | int | `3` | `connect()` 的重试次数 |
| `pool_size` | int | `5` | 最大存活连接数（空闲 + 使用中） |
| `enable_history` | bool | `True` | 是否记录 SQL 历史 |
| `history_max_records` | int | `100` | 历史最多保留条数 |
| `history_auto_save` | bool | `False` | 是否自动落盘 |
| `history_save_path` | str \| None | `None` | 自动落盘路径 |

构造时**不会**建立连接；调用 `connect()` 或 `from_dict(..., connect=True)` 才连接。

### `from_dict(cfg, connect=False)`

接受 dict / JSON 字符串；支持 `{"mysql": {...}}` 嵌套。

```python
db = Mysqlop.from_dict({
    "host": "127.0.0.1", "port": 3306,
    "user": "root", "passwd": "123456", "database": "demo",
    "charset": "utf8mb4", "pool_size": 5, "enable_history": False,
}, connect=True)
```

字段别名：`username`→`user`，`password`→`passwd`，`db`→`database`。
`connect=True` 或配置里 `"connect": true` 时构造后立即连接。

### `from_json(text, connect=False)` / `open(cfg)`

`from_json` 为语义化别名；`open(cfg)` 等价于 `from_dict(cfg, connect=True)`。

```python
db = Mysqlop.open('{"host":"127.0.0.1","port":3306,"user":"root","passwd":"123456","database":"demo"}')
```

### 连接管理

| 方法 | 返回 | 说明 |
|---|---|---|
| `connect()` | None | 建立连接，失败重试 `reconnect_retries` 次 |
| `close()` | None | 释放当前连接回池 |
| `commit()` | None | 提交事务 |
| `rollback()` | None | 回滚事务 |
| `transaction()` | 上下文管理器 | `with db.transaction(): ...`，异常自动回滚 |
| `__enter__` / `__exit__` | — | `with Mysqlop(...) as db:` 自动连接/提交/关闭 |

`connect()` 失败抛 `SQLExecutionError`；`with db.transaction()` 内异常会回滚，并把原异常包装为 `SQLExecutionError` 后抛出（原异常保留在 `__cause__`，`except RuntimeError` 仍然有效）。

---

## 2. 字典 / JSON 操作入口

### `apply(spec, raise_on_error=False) -> dict`

```python
result = db.apply({
    "action": "select", "table": "users",
    "conditions": {"age": {"$gt": 18}, "name": {"$like": "张%"}},
    "order": {"age": "desc"}, "fields": ["id", "name", "age"],
    "limit": 20, "offset": 0,
})
```

返回：

```python
{"ok": True, "action": "select", "data": [...], "count": 20, "error": None}
```

### 支持的字段

| 字段 | 用于 | 说明 |
|---|---|---|
| `action` / `operation` | 全部 | `select` `insert` `update` `delete` `upsert` `create_table` `drop_table` `batch_insert` `execute` |
| `table` / `tablename` | 全部 | 表名；省略时使用 `select_table()` 选中的表 |
| `conditions` | select/update/delete | 字典；见第 3 节操作符 |
| `order` | select | 字典，`{"字段": True}` 升序、`False` 降序；也接受 `"asc"/"desc"` |
| `fields` | select | 列表 |
| `group_by` | select | 列表 |
| `limit` / `offset` | select | int |
| `bool_dict` | select | `True` 返回列式字典 |
| `stream` | select | `True` 返回生成器（`count` 为 `None`） |
| `size` | select/batch_insert | 流式批大小 / 批量大小 |
| `use_query_cache` | select | 默认 `True`；`False` 时注入 `SQL_NO_CACHE` |
| `record` | insert/upsert | 单个 dict 或 dict 列表 |
| `records` | batch_insert | dict 列表 |
| `values` | update | dict |
| `unique_fields` | upsert | 列表 |
| `ignore_duplicates` | insert | bool，使用 `INSERT IGNORE` |
| `return_id` | insert | `True` 返回自增 ID |
| `attr_dict` / `attributes` / `columns` | create_table | 字段定义 dict |
| `primary_key` | create_table | 字符串或列表 |
| `bool_id` / `bool_autoselect` | create_table | 同同名方法参数 |
| `if_exists` | drop_table | 默认 `True` |
| `sql` / `params` / `user_tag` | execute | 原生 SQL |

### 各 action 的返回

| action | `data` | `count` |
|---|---|---|
| `select` | 列表 / 列式字典 / 生成器 | 行数（stream 时 `None`） |
| `insert` | 自增 ID（`return_id=True`）或 `None` | 插入条数 |
| `update` | 影响行数（int） | 影响行数 |
| `delete` | 影响行数（int） | 影响行数 |
| `upsert` | `True` | 1 |
| `batch_insert` | 总插入条数 | 总条数 |
| `create_table` / `drop_table` | 方法返回值（通常 `None`） | `None` |
| `execute` | 原始结果 | 结果行数（能推算时） |

失败时：

```python
{"ok": False, "action": "select", "data": None, "count": None, "error": "..."}
```

### 完整示例

```python
# 建表
db.apply({"action": "create_table", "table": "t_user",
          "attributes": {"id": "INT AUTO_INCREMENT PRIMARY KEY",
                         "name": "VARCHAR(64)", "age": "INT"}})

# 插入
db.apply({"action": "insert", "table": "t_user",
          "record": {"name": "张三", "age": 20}, "return_id": True})

# 批量插入（默认整批一个事务）
db.apply({"action": "batch_insert", "table": "t_user",
          "records": [{"name": "李四", "age": 21}, {"name": "王五", "age": 22}]})

# 查询
db.apply({"action": "select", "table": "t_user",
          "conditions": {"age": {"$gte": 21}}, "order": {"age": False}})

# 更新
db.apply({"action": "update", "table": "t_user",
          "values": {"age": 23}, "conditions": {"name": "李四"}})

# upsert
db.apply({"action": "upsert", "table": "t_user",
          "record": {"id": 1, "name": "张三", "age": 24},
          "unique_fields": ["id"]})

# 原生 SQL
db.apply({"action": "execute", "sql": "SHOW TABLES"})
```

---

## 3. 查询条件（字典）

```python
conditions = {
    "age": 18,                          # 等于
    "age": {"$gt": 18},                 # 大于
    "name": {"$like": "张%"},           # LIKE
    "id": {"$in": [1, 2, 3]},           # IN
    "age": {"$between": [18, 30]},      # BETWEEN
    "deleted_at": {"$is": None},        # IS NULL
    "deleted_at": {"$isNot": None},     # IS NOT NULL
    "a": {"$eq": 1, "$lt": 10},         # 同一字段多条件（AND）
}
```

操作符大小写不敏感（`$isNot` / `$ISNOT` 均可）。支持：

`>` `<` `>=` `<=` `=` `!=` `<>` `LIKE` `NOT LIKE` `IN` `NOT IN`
`BETWEEN` `NOT BETWEEN` `IS` `IS NOT`，以及 `$gt $lt $gte $lte $eq $ne $like $nlike $in $nin $between $nbetween $is $isNot $regex`。

顶层还支持 `$or` / `$and`：

```python
{"$or": [{"age": {"$lt": 18}}, {"age": {"$gt": 60}}]}
```

---

## 4. 方法参考

### 4.1 写入

#### `insert(tablename="", record=None, ignore_duplicates=False, return_id=False, **kwargs)`

- `record`：单个 dict 或 dict 列表。
- `ignore_duplicates=True` → `INSERT IGNORE`。
- `return_id=True` → 返回最后插入 ID，否则返回 `None`。
- 异常：`ValueError`（参数非法）、`SQLExecutionError`（执行失败）。

```python
new_id = db.insert("t_user", {"name": "赵六", "age": 30}, return_id=True)
```

#### `update(tablename="", update_values=None, conditions=None, **kwargs) -> int`

返回影响行数。`conditions` 为空时更新全表（请谨慎）。

```python
n = db.update("t_user", {"age": 31}, {"name": "赵六"})
```

#### `delete(tablename="", conditions=None, **kwargs) -> int`

返回删除行数；`conditions` 为空时清空全表。

#### `upsert(tablename, record, unique_fields, **kwargs) -> bool`

`INSERT ... ON DUPLICATE KEY UPDATE`；`unique_fields` 中的字段不参与更新。

#### `batch_insert(tablename, records, size=1000, atomic=True, **kwargs) -> int`

- 分片执行 `INSERT`，返回总插入条数。
- `atomic=True`（默认）：所有批次同一事务，任一批失败整体回滚；`atomic=False` 按批写入，已提交的批次不会回滚。

### 4.2 查询

#### `select(tablename="", conditions=None, order=None, fields=None, group_by=None, limit=None, offset=None, bool_dict=False, stream=False, size=5000, use_index_hint=False, use_server_side_cursor=True, use_query_cache=True, user_tag=None, **kwargs)`

| 返回形态 | 条件 |
|---|---|
| `List[dict]` | 默认 |
| `Dict[str, List]` | `bool_dict=True` |
| `Generator[dict]` | `stream=True`（服务端游标，减少内存） |

- `conditions/order` 为字典，`fields/group_by` 为列表。
- `stream=True` 时 `size` 控制每次读取量；生成器结束时才记录历史。
- `use_query_cache=False` 才会注入 `SQL_NO_CACHE`。

```python
rows = db.select("t_user", conditions={"age": {"$gt": 18}},
                 order={"age": False}, fields=["id", "name"], limit=10)

cols = db.select("t_user", fields=["name"], bool_dict=True)
# {"name": ["张三", "李四"]}

for row in db.select("t_user", stream=True, size=1000):
    ...
```

#### `paginate(tablename="", conditions=None, fields=None, order=None, page=1, page_size=100) -> (List[dict], int)`

返回 `(当前页数据, 总条数)`。

#### `join(main_table, joins, conditions=None, fields=None, order=None, limit=None, offset=None, bool_dict=False, **kwargs)`

`joins` 为 `[(表名, 别名, JoinType, {主表字段: 连接表字段})]`。

```python
from hzgt.tools import JoinType
rows = db.join("t_user", [("t_order", "o", JoinType.LEFT, {"id": "user_id"})],
               fields={"t0": ["id", "name"], "o": ["amount"]})
```

#### `shard_query(tablename, id_field, conditions=None, fields=None, shard_size=10000, process_func=None)`

按主键 keyset 分片（`id > last_id` + `LIMIT`），适合大表遍历。

- 若 `fields` 不含 `id_field`，结果会自动补上该列以推进分片。
- `process_func(shard_rows)` 的返回值非空时会收集到结果列表。

```python
def handle(rows):
    return len(rows)

total = sum(db.shard_query("t_log", "id", shard_size=5000, process_func=handle))
```

#### `analyze_query(sql, args=None) -> dict`

执行 `EXPLAIN` 并返回分析结果。

### 4.3 库 / 表管理

| 方法 | 说明 |
|---|---|
| `select_db(dbname)` | 切换数据库 |
| `select_table(tablename)` | 记住当前表（`apply` 可省略 `table`） |
| `get_curdb()` / `get_curtable()` / `get_curuser()` | 当前库 / 表 / 用户 |
| `get_version()` | 服务器版本 |
| `get_all_db()` / `get_all_nonsys_db()` | 所有库 / 非系统库 |
| `get_tables(dbname="")` | 表列表 |
| `get_columns(tablename)` | 列信息 |
| `get_table_index(tablename="")` | 索引信息（`SHOW INDEX`，字段为 `Key_name/Column_name/...`） |
| `table_exists(tablename)` | bool |
| `create_db(dbname, bool_autoselect=True)` / `drop_db(dbname)` | 建/删库 |
| `create_table(tablename, attr_dict, primary_key=None, bool_id=True, bool_autoselect=True)` | 建表；参数名 `attr_dict` 保持不变 |
| `drop_table(tablename="", if_exists=True)` / `purge(tablename="")` | 删表 / 清空表 |
| `get_permissions()` | `{库名: [权限...]}` |
| `change_passwd(username, new_password, host="localhost")` | 改密码 |

### 4.4 历史记录

| 方法 | 说明 |
|---|---|
| `get_all_sql_history() -> List[dict]` | 全部历史，13 个键：`id, sql, params, execution_time, duration, status, affected_rows, result_count, error_message, database, table, operation_type, user_tag` |
| `get_sql_history_statistics()` | 统计信息 |
| `clear_sql_history(keep_recent=0)` | 清理历史 |
| `export_sql_history(file_path)` / `import_sql_history(file_path)` | 导入导出 |
| `enable_sql_history_auto_save(save_path)` / `disable_sql_history_auto_save()` | 自动落盘 |
| `print_sql_history(count=10)` | 打印最近 N 条 |

---

## 5. 异常

| 场景 | 异常 |
|---|---|
| 连接失败 / 执行失败 | `SQLExecutionError`（`RuntimeError` 子类） |
| 表名/条件/参数非法 | `ValueError` |
| 当前未选表却调用依赖表的方法 | `RuntimeError` |
| 连接池等待超时 | `RuntimeError("连接池已满，无法获取连接")` |

`apply()` 默认捕获为 `{"ok": False, "error": "..."}`，不抛异常。

---

## 6. 行为约定

- `update` / `delete` 返回影响行数。
- 连接为 `autocommit=False`：非事务下 DML/DDL 自动提交；需要多语句原子性请用 `with db.transaction():`。
- `batch_insert` 默认原子；需要部分写入时传 `atomic=False`。
- 流式查询默认不改写 SQL；需要 `SQL_NO_CACHE` 时传 `use_query_cache=False`。
- `get_table_index` 返回 `SHOW INDEX` 字段（`Column_name` / `Key_name`）。

---

## 7. 内部结构

对外入口为 `Mysqlop`，构造参数、公开方法签名、返回值与异常行为保持一致；
`from_dict / from_json / open / apply` 与直接调用底层方法并存。

内部实现位于 `hzgt/tools/SQL/sqlcore/mysql_runtime.py`，按职责拆分：

| 协作者 | 职责 |
|---|---|
| `MySQLState` | 连接、当前库/表、事务标记的共享状态 |
| `MySQLHistoryManager` | 历史记录写入、统计、导入导出 |
| `MySQLConnectionManager` | 取还连接、重试、提交/回滚、`transaction()` |
| `MySQLExecutor` | 单条/批量/流式 SQL 执行、自动提交 |
| `MySQLMeta` | 元数据查询、建删库表、权限与改密 |
| `MySQLDataAccess` | 增删改查、upsert、分页/分片/连接/批量 |

这些类属于实现细节，不建议外部直接依赖；日常使用继续面向 `Mysqlop` 即可。
