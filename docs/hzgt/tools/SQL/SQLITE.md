# SQLiteop（SQLite）

`from hzgt.tools import SQLiteop`

SQLite 的字典 / JSON 封装：建表、增删改查、upsert、分页、事务、批量、CSV、备份与 SQL 历史。

`SQLiteop` 仍是唯一对外入口；内部按「状态 / 历史 / 连接与事务 / 执行 / 元数据与库表 / 数据操作 / 维护」拆到了 `sqlcore/sqlite_runtime.py`，构造参数和公开方法签名保持不变（见第 7 节）。

---

## 1. 构造与连接

### `SQLiteop(db_name, logger=None)`

| 参数 | 类型 | 默认 | 说明 |
|---|---|---|---|
| `db_name` | str | — | 数据库文件路径，可为 `":memory:"` |
| `logger` | Logger \| None | `None` | 不传则内部 `set_log("hzgt.sqlite", logs/sqlite)` |

构造不会建表；文件不存在时会在首次写入时自动创建。
构造参数没有变化，因此历史记录没有构造参数：默认开启（最多 100 条，仅内存），可通过 `db.enable_history = False` 关闭。

### `from_dict(cfg)` / `from_json(text)` / `open(cfg)`

```python
db = SQLiteop.from_dict({"db_name": "demo.db"})
db = SQLiteop.from_json('{"sqlite": {"path": "demo.db"}}')
db = SQLiteop.open({"database": "demo.db"})
```

字段别名：`db_name` / `database` / `path` / `db`；支持 `{"sqlite": {...}}` 嵌套。
SQLite 无需建立全局连接，`open()` 与构造等价。

### 连接与事务

| 方法 | 返回 | 说明 |
|---|---|---|
| `connect()` | `sqlite3.Connection` | 建立 / 复用持久连接（事务或 `with` 上下文使用） |
| `close()` | None | 关闭持久连接；未提交事务先回滚 |
| `commit()` / `rollback()` | None | 提交 / 回滚持久连接上的事务 |
| `transaction()` | 上下文管理器 | `with db.transaction(): ...`，支持嵌套计数 |
| `with SQLiteop(...) as db:` | — | 进入时 `connect()`，退出时提交 / 回滚并关闭 |

```python
with SQLiteop("demo.db") as db:
    with db.transaction():
        db.insert("user", {"id": 1, "name": "张三"})
        db.insert("user", {"id": 2, "name": "李四"})
```

- 无事务时每条语句使用独立短连接并立即提交。
- 嵌套事务只有最外层结束时才真正提交 / 回滚；内层异常会回滚整个最外层事务。
- `transaction()` 内异常会回滚并包装为 `SQLExecutionError`（原异常保留在 `__cause__`）。

---

## 2. 字典 / JSON 操作入口

### `apply(spec, raise_on_error=False) -> dict`

```python
db.apply({"action": "create_table", "table": "user",
          "columns": {"id": "INTEGER PRIMARY KEY", "name": "TEXT", "age": "INTEGER"}})

db.apply({"action": "insert", "table": "user",
          "record": {"id": 1, "name": "张三", "age": 20}})

db.apply({"action": "select", "table": "user",
          "conditions": {"age": {"$gte": 18}}, "order": {"age": False}})

db.apply({"action": "upsert", "table": "user",
          "record": {"id": 1, "name": "张三", "age": 21}, "unique_fields": ["id"]})
```

返回统一结构：

```python
{"ok": True, "action": "select", "data": [...], "count": 2, "error": None}
```

### 支持的 action

| action | 关键字段 | `data` | `count` |
|---|---|---|---|
| `select` | `table` `conditions` `order` `fields` `group_by` `limit` `offset` `bool_dict` | 列表 / 列式字典 | 行数 |
| `insert` | `record`（dict 或 list） `ignore_duplicates` `return_id` | 自增 ID 或 `None` | 插入条数 |
| `update` | `values`（或 `record`） `conditions` | 影响行数 int | 影响行数 |
| `delete` | `conditions` | 影响行数 int | 影响行数 |
| `upsert` | `table` `record` `unique_fields` | `True` | 1 |
| `create_table` | `columns`（别名 `attributes` / `attr_dict`） `primary_key` `if_not_exists` | `None` | `None` |
| `drop_table` | `if_exists` | `None` | `None` |
| `batch_insert` | `records`（或 `record`） `size`（或 `batch_size`） | 总插入条数 int | 条数 |
| `execute` / `sql` | `sql` `params` | 读：`list`；写：`int` | 可推算时 |

失败统一返回 `{"ok": False, ..., "error": "..."}`，默认不抛异常；`raise_on_error=True` 时恢复抛出。

### 完整示例

```python
# 建表并自动记住当前表
db.apply({"action": "create_table", "table": "user",
          "columns": {"id": "INTEGER PRIMARY KEY", "name": "TEXT", "age": "INTEGER"}})

# 插入（省略 table 时使用当前表）
db.apply({"action": "insert", "record": {"id": 1, "name": "张三", "age": 20}})

# 批量插入
db.apply({"action": "batch_insert",
          "records": [{"id": 2, "name": "李四", "age": 21},
                      {"id": 3, "name": "王五", "age": 22}]})

# 查询
db.apply({"action": "select", "conditions": {"age": {"$gte": 21}},
          "order": {"age": False}, "limit": 10})

# 更新 / 删除（count 为影响行数）
db.apply({"action": "update", "values": {"age": 23}, "conditions": {"id": 2}})
db.apply({"action": "delete", "conditions": {"id": 3}})

# upsert
db.apply({"action": "upsert", "record": {"id": 1, "name": "张三", "age": 24},
          "unique_fields": ["id"]})

# 原生 SQL
db.apply({"action": "execute", "sql": "SELECT COUNT(*) AS c FROM user"})
```

### `execute` 的返回类型

| SQL 类型 | 返回 |
|---|---|
| `SELECT` / `PRAGMA` / `WITH` / `EXPLAIN` / `DESCRIBE` | `List[dict]`（无结果为 `[]`） |
| `INSERT` / `UPDATE` / `DELETE` / DDL | `int` 影响行数 |

```python
rows = db.execute("SELECT * FROM user WHERE age > ?", (18,))
affected = db.execute("UPDATE user SET age = ? WHERE id = ?", (21, 1))
```

---

## 3. 查询条件

`conditions` 为字典，操作符大小写不敏感：

```python
conditions = {
    "age": 18,
    "age": {"$gt": 18},
    "name": {"$like": "张%"},           # SQLite 默认 LIKE 不区分大小写
    "id": {"$in": [1, 2, 3]},
    "age": {"$between": [18, 30]},
    "deleted_at": {"$is": None},
    "$or": [{"age": {"$lt": 18}}, {"age": {"$gt": 60}}],
}
```

支持 `>` `<` `>=` `<=` `=` `!=` `<>` `LIKE` `NOT LIKE` `IN` `NOT IN`
`BETWEEN` `NOT BETWEEN` `IS` `IS NOT`，以及 `$gt $lt $gte $lte $eq $ne $like $nlike $in $nin $between $nbetween $is $isNot`；顶层支持 `$or` / `$and`。

`order={"age": False}` 为降序；`fields=["id", "name"]`；`bool_dict=True` 返回列式字典。

---

## 4. 方法参考

### 4.1 建表 / 删表

#### `create_table(table_name, columns, primary_key=None, if_not_exists=True, **kwargs) -> None`

`columns` 形如 `{"id": "INTEGER PRIMARY KEY", "name": "TEXT"}`；表名只允许字母、数字和下划线。

```python
db.create_table("user", {"id": "INTEGER PRIMARY KEY", "name": "TEXT"})
db.create_table("orders", {"user_id": "INTEGER", "amount": "REAL"},
                primary_key=["user_id", "amount"])
db.create_table("log", {"id": "INTEGER", "msg": "TEXT"},
                indices=[{"columns": ["msg"], "unique": False}])
```

其他 `kwargs`：`foreign_keys={列: {table, column, on_delete, on_update}}`、`without_rowid=True`、`indices=[{name, columns, unique}]`。
建表成功后会自动 `select_table(table_name)`。

#### `drop_table(table_name="", if_exists=True) -> None`

省略表名时删除当前表；若删除的是当前表会清除选择。

### 4.2 写入

| 方法 | 返回 | 说明 |
|---|---|---|
| `insert(table_name="", record=None, return_id=False, **kwargs)` | `None` / 自增 ID | `record` 可为 dict 或 dict 列表；`return_id` 仅单条有效 |
| `update(table_name="", update_values=None, conditions=None)` | int | 影响行数 |
| `delete(table_name="", conditions=None)` | int | 影响行数 |
| `upsert(table_name, record, unique_fields)` | bool | 原生 `ON CONFLICT`，`unique_fields` 必填 |
| `batch_insert(table_name, records, batch_size=1000, **kwargs)` | int | 总插入条数；各记录键必须一致 |
| `execute(sql, args=None)` | list / int | 见第 2 节 |
| `executemany(sql, args_list)` | int | 影响行数；空列表返回 `None` |

```python
new_id = db.insert("user", {"id": 4, "name": "赵六"}, return_id=True)

# 存在则更新，不存在则插入
db.upsert("user", {"id": 4, "name": "赵六", "age": 30}, ["id"])

# 批量默认逐批提交；需要整体回滚时传 atomic=True
db.batch_insert("user", [{"id": 5, "name": "孙七"}, {"id": 6, "name": "周八"}],
                atomic=True)
```

批量插入字段不一致会抛 `ValueError`（不会静默补 `NULL`）。

### 4.3 查询、分页与联表

```python
rows = db.select("user", conditions={"age": {"$gt": 18}},
                 order={"age": False}, fields=["id", "name"], limit=10)

cols = db.select("user", fields=["name"], bool_dict=True)
# {"name": ["张三", "李四"]}

data, total = db.paginate("user", conditions={"age": {"$gte": 18}},
                          order={"id": True}, page=1, page_size=20)
```

| 方法 | 返回 |
|---|---|
| `select(table_name="", conditions=None, order=None, fields=None, limit=None, offset=None, bool_dict=False, **kwargs)` | 列表 / 列式字典 |
| `paginate(table_name="", conditions=None, fields=None, order=None, page=1, page_size=100)` | `(当前页数据, 总记录数)` |
| `join(main_table, joins, conditions=None, fields=None, order=None, limit=None, offset=None, bool_dict=False)` | 查询结果 |

`joins` 为 `[(表名, 别名, JoinType, {主表字段: 连接表字段})]`；`fields` 为 `{表别名: [列名...]}`。

```python
from hzgt.tools import JoinType

rows = db.join("user", [("orders", "o", JoinType.LEFT, {"id": "user_id"})],
               fields={"t0": ["id", "name"], "o": ["amount"]})
```

### 4.4 元信息

| 方法 | 返回 |
|---|---|
| `get_curdb()` | 当前数据库文件路径 |
| `get_curtable()` | 当前表名；未选择时抛 `RuntimeError` |
| `get_tables()` | `List[str]`，空库为 `[]` |
| `table_exists(table)` | bool |
| `get_columns(table)` | 列名列表 |
| `column_exists(table, column)` | bool |
| `select_table(table)` | 记录当前表（`apply` 可省略 `table`） |

### 4.5 维护

| 方法 | 说明 |
|---|---|
| `enable_wal()` | 开启 WAL 模式 |
| `migrate_db(table_name, new_columns)` | 为表补充缺失列（已存在跳过） |
| `export_to_csv(table_name, csv_path)` | 导出（UTF-8，含表头） |
| `import_from_csv(table_name, csv_path)` | 导入（UTF-8，表头必须匹配表字段） |
| `execute_sql_script(script_path)` | 执行 `.sql` 脚本 |
| `backup_db(target_db)` | 在线备份到目标库 |

### 4.6 历史记录

历史默认开启（最多 100 条，仅内存），记录字段与 Mysqlop 相同：`id, sql, params, execution_time, duration, status, affected_rows, result_count, error_message, database, table, operation_type, user_tag`。其中 `database` 为 SQLite 文件路径。

| 方法 | 说明 |
|---|---|
| `get_all_sql_history() -> List[dict]` | 全部历史；未启用时 `[]` |
| `get_sql_history_statistics()` | 统计信息 |
| `clear_sql_history(keep_recent=0)` | 清理历史 |
| `export_sql_history(file_path)` / `import_sql_history(file_path)` | `.json` 或 pickle |
| `enable_sql_history_auto_save(save_path)` / `disable_sql_history_auto_save()` | 自动落盘 |
| `print_sql_history(count=10)` | 打印最近 N 条摘要 |

```python
db.print_sql_history(5)
db.export_sql_history("logs/sqlite_history.json")
db.enable_history = False          # 关闭后续记录
```

---

## 5. 异常

| 场景 | 异常 |
|---|---|
| SQL 执行失败 / 表不存在 | `SQLExecutionError`（`RuntimeError` 子类） |
| `transaction()` 内异常 | `SQLExecutionError`（原异常在 `__cause__`） |
| 批量记录字段不一致 | `ValueError` |
| 表名非法 / 未指定表 | `ValueError` |
| 未选择表却调用 `get_curtable()` | `RuntimeError` |
| CSV / 脚本 / 备份失败 | `RuntimeError`（SQL 错误保留为 `SQLExecutionError`） |

`apply()` 默认捕获为 `{"ok": False, "error": "..."}`，不抛异常。

---

## 6. 行为约定

- `apply` 的 `update/delete` 会把影响行数同时写入 `data` 和 `count`。
- `transaction()` 内的异常会包装为 `SQLExecutionError`（继承 `RuntimeError`）。
- 提供 `upsert`、`paginate`、`get_curdb/get_curtable` 与整套历史记录方法。
- 历史记录默认开启（仅内存、上限 100 条）；不需要时设 `db.enable_history = False`。
- `batch_insert` 默认逐批提交；需要整批原子性时显式传 `atomic=True`。
- `execute()`：读语句固定返回 `list`，写语句返回 `int`；`update/delete` 也返回 int。
- `with db.transaction()` 为真实事务；`with SQLiteop(...)` 会持有连接。
- `get_tables()` 空库返回 `[]`。
- CSV 统一使用 UTF-8；GBK 文件需先转码。
- `JoinType` 统一为 `sqlcore.JoinType`，`JoinType.FULL.value == "FULL JOIN"`。

---

## 7. 内部结构

`SQLiteop` 组合 `hzgt/tools/SQL/sqlcore/sqlite_runtime.py` 中的协作者，自身负责对外转发：

| 协作者 | 职责 |
|---|---|
| `SQLiteState` | 持久连接、当前表、事务层数的共享状态 |
| `SQLiteHistoryManager` | 历史记录写入、统计、导入导出 |
| `SQLiteConnectionManager` | 持久连接、短连接获取、嵌套事务、`transaction()` |
| `SQLiteExecutor` | 单条 / 批量 / 查询执行、自动提交与历史 |
| `SQLiteMeta` | 表名 / 列查询、建删表、加列迁移 |
| `SQLiteDataAccess` | 增删改查、upsert、分页、批量、连接查询 |
| `SQLiteMaintenance` | WAL、CSV、SQL 脚本、备份 |

这些类属于实现细节，不建议外部直接依赖；日常使用继续面向 `SQLiteop`。
