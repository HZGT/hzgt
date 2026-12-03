# Pgop（PostgreSQL）

`from hzgt.tools import Pgop`

PostgreSQL 的字典 / JSON 封装，对外风格与 `Mysqlop` 一致：构造、`from_dict / from_json / open`、`apply(spec)`、增删改查、upsert、建删表、批量插入、分页、事务与 SQL 历史。

驱动采用懒加载：模块导入时不会 `import psycopg / psycopg2`，环境里没装驱动也不会影响 `import hzgt`；真正连接时才给出安装提示。

---

## 1. 安装驱动

优先使用 psycopg（v3），没有时回退 psycopg2：

```bash
pip install "psycopg[binary]>=3.1"     # 推荐
# 或
pip install psycopg2-binary
```

`requirements.txt` 已包含 `psycopg2-binary`。两者都未安装时，调用 `connect()` / `open()` 会抛：

```text
SQLExecutionError: 未检测到 PostgreSQL 驱动，请先安装：pip install "psycopg[binary]>=3.1" 或 pip install psycopg2-binary
```

---

## 2. 构造与连接

### `Pgop(...)`

```python
Pgop(host="127.0.0.1", port=5432, user="postgres", passwd="", database=None,
     charset="utf8", logger=None, autoreconnect=True, reconnect_retries=3,
     pool_size=5, enable_history=True, history_max_records=100,
     history_auto_save=False, history_save_path=None,
     schema="public", connect_timeout=10)
```

| 参数 | 类型 | 默认 | 说明 |
|---|---|---|---|
| `host` / `port` | str / int | `"127.0.0.1"` / `5432` | 数据库地址与端口 |
| `user` / `passwd` | str | `"postgres"` / `""` | 账号密码 |
| `database` | str \| None | `None` | 数据库名 |
| `charset` | str | `"utf8"` | 保留参数；连接后统一使用 UTF-8 |
| `logger` | Logger \| None | `None` | 不传则内部 `set_log("hzgt.postgres", logs/postgres)` |
| `autoreconnect` | bool | `True` | 连接断开时自动重连 |
| `reconnect_retries` | int | `3` | `connect()` 的重试次数 |
| `pool_size` | int | `5` | 为与 `Mysqlop` 构造参数对齐而保留；当前复用单条持久连接 |
| `enable_history` | bool | `True` | 是否记录 SQL 历史 |
| `history_max_records` | int | `100` | 历史最多保留条数 |
| `history_auto_save` | bool | `False` | 是否自动落盘 |
| `history_save_path` | str \| None | `None` | 自动落盘路径 |
| `schema` | str | `"public"` | 默认 schema；非 `public` 时连接后设置 `search_path` |
| `connect_timeout` | int | `10` | 连接超时秒数 |

构造时**不会**加载驱动、也不会建立连接；调用 `connect()` 或 `open()` 才连接。

### `from_dict(cfg, connect=False)`

接受 dict / JSON 字符串；支持 `{"postgres": {...}}` 或 `{"pg": {...}}` 嵌套。

```python
db = Pgop.from_dict({
    "host": "127.0.0.1", "port": 5432,
    "user": "postgres", "passwd": "123456", "database": "demo",
    "schema": "public", "enable_history": True,
}, connect=True)
```

字段别名：`username`→`user`，`password`→`passwd`，`db`→`database`。
`connect=True` 或配置里 `"connect": true` 时构造后立即连接。

### `from_json(text, connect=False)` / `open(cfg)`

```python
db = Pgop.from_json('{"host":"127.0.0.1","port":5432,"user":"postgres",'
                    '"passwd":"123456","database":"demo"}', connect=True)
db = Pgop.open({"host": "127.0.0.1", "user": "postgres",
                "passwd": "123456", "database": "demo"})
```

`open(cfg)` 等价于 `from_dict(cfg, connect=True)`。

### 连接与事务

| 方法 | 返回 | 说明 |
|---|---|---|
| `connect()` / `start()` | None | 建立连接，失败重试 `reconnect_retries` 次 |
| `close()` / `disconnect()` | None | 关闭连接；未提交事务先回滚 |
| `commit()` / `rollback()` | None | 提交 / 回滚 |
| `transaction()` | 上下文管理器 | `with db.transaction(): ...`，嵌套使用 SAVEPOINT |
| `with Pgop(...) as db:` | — | 进入时连接，退出时回滚 / 提交并关闭 |

```python
with Pgop.open(cfg) as db:
    with db.transaction():
        db.insert("t_user", {"name": "张三"})
        db.insert("t_user", {"name": "李四"})
```

- 非事务模式下每条语句执行成功后自动提交。
- 嵌套 `transaction()` 使用 `SAVEPOINT`：内层回滚只撤销内层，最外层才真正提交 / 回滚。
- `transaction()` 内异常会回滚并包装为 `SQLExecutionError`（原异常在 `__cause__`）。

### 当前 schema

| 方法 | 说明 |
|---|---|
| `select_db(schema)` | 切换当前 schema（执行 `SET search_path TO schema, public`） |
| `get_curdb()` | 返回当前 schema 名（与 Mysqlop 的 `get_curdb` 对齐） |
| `select_table(tablename)` / `get_curtable()` | 记录 / 读取当前表；未选择时抛 `RuntimeError` |

PostgreSQL 的数据库在连接时固定，切换的是 schema；`apply` 省略 `table` 时使用当前表。

---

## 3. 字典 / JSON 操作入口

### `apply(spec, raise_on_error=False) -> dict`

```python
result = db.apply({
    "action": "select", "table": "t_user",
    "conditions": {"age": {"$gt": 18}, "name": {"$like": "张%"}},
    "order": {"age": False}, "fields": ["id", "name", "age"],
    "limit": 20, "offset": 0,
})
```

返回：

```python
{"ok": True, "action": "select", "data": [...], "count": 20, "error": None}
```

### 支持的动作

| action | 关键字段 | `data` | `count` |
|---|---|---|---|
| `select` | `table` `conditions` `order` `fields` `group_by` `limit` `offset` `bool_dict` | 列表 / 列式字典 | 行数 |
| `insert` | `record`（dict 或 list） `ignore_duplicates` `return_id` | 自增 ID 或 `None` | 插入条数 |
| `update` | `values`（或 `record`） `conditions` | 影响行数 int | 影响行数 |
| `delete` | `conditions` | 影响行数 int | 影响行数 |
| `upsert` | `record` `unique_fields` | `True` | 1 |
| `create_table` | `attr_dict` / `attributes` / `columns` `primary_key` `bool_id` `bool_autoselect` | `None` | `None` |
| `drop_table` | `if_exists` | `None` | `None` |
| `batch_insert` | `records`（或 `record`） `size` | 总插入条数 int | 条数 |
| `execute` / `sql` | `sql` `params` | 读：`list`；写：`int` | 可推算时 |

失败统一返回 `{"ok": False, ..., "error": "..."}`，默认不抛异常；`raise_on_error=True` 时恢复抛出。

### 完整示例

```python
from hzgt.tools import Pgop

db = Pgop.open({
    "host": "127.0.0.1", "port": 5432,
    "user": "postgres", "passwd": "123456", "database": "demo",
})

# 建表：bool_id=True 时自动补 id SERIAL 主键
db.apply({"action": "create_table", "table": "t_user",
          "attributes": {"name": "VARCHAR(64)", "age": "INT"}})

# 插入并返回自增 id
db.apply({"action": "insert", "table": "t_user",
          "record": {"name": "张三", "age": 20}, "return_id": True})

# 批量插入（默认整批一个事务）
db.apply({"action": "batch_insert", "table": "t_user",
          "records": [{"name": "李四", "age": 21},
                      {"name": "王五", "age": 22}]})

# 查询
db.apply({"action": "select", "table": "t_user",
          "conditions": {"age": {"$gte": 21}}, "order": {"age": False}})

# 更新 / 删除
db.apply({"action": "update", "table": "t_user",
          "values": {"age": 23}, "conditions": {"name": "李四"}})
db.apply({"action": "delete", "table": "t_user", "conditions": {"name": "王五"}})

# upsert（需要唯一约束 / 主键）
db.apply({"action": "upsert", "table": "t_user",
          "record": {"id": 1, "name": "张三", "age": 24},
          "unique_fields": ["id"]})

# 原生 SQL
db.apply({"action": "execute", "sql": "SELECT COUNT(*) AS c FROM t_user"})
```

---

## 4. 查询条件

与 MySQL / SQLite 使用同一套字典条件，占位符为 `%s`：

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

操作符大小写不敏感。顶层支持：

```python
{"$or": [{"age": {"$lt": 18}}, {"age": {"$gt": 60}}]}
{"$and": [{"age": {"$gte": 18}}, {"city": "上海"}]}
```

---

## 5. 方法参考

### 5.1 写入

#### `insert(tablename="", record=None, ignore_duplicates=False, return_id=False, **kwargs)`

- `record`：单个 dict 或 dict 列表（列表会生成一条多行 `INSERT`）。
- `ignore_duplicates=True` → `ON CONFLICT DO NOTHING`。
- `return_id=True` → 使用 `RETURNING "id"` 返回自增值；也可传 `returning="列名"`。
- 异常：`ValueError`（参数非法）、`SQLExecutionError`（执行失败）。

```python
new_id = db.insert("t_user", {"name": "赵六", "age": 30}, return_id=True)
```

#### `update(tablename="", update_values=None, conditions=None, **kwargs) -> int`

返回影响行数；`conditions` 为空时更新全表（请谨慎）。

#### `delete(tablename="", conditions=None, **kwargs) -> int`

返回删除行数；`conditions` 为空时清空全表。

#### `upsert(tablename, record, unique_fields, **kwargs) -> bool`

`INSERT ... ON CONFLICT (unique_fields) DO UPDATE SET col = EXCLUDED.col`。

- `unique_fields` 必填，且库里必须有对应主键 / 唯一索引。
- 记录只包含唯一字段时退化为 `DO NOTHING`。

#### `batch_insert(tablename, records, size=1000, atomic=True, **kwargs) -> int`

- 每 `size` 条生成一条多行 `INSERT`，返回总插入条数。
- `atomic=True`（默认）时所有批次同一事务，任一批失败整体回滚；`atomic=False` 时保留已成功批次。

### 5.2 查询

#### `select(tablename="", conditions=None, order=None, fields=None, group_by=None, limit=None, offset=None, bool_dict=False, **kwargs)`

| 返回形态 | 条件 |
|---|---|
| `List[dict]` | 默认 |
| `Dict[str, List]` | `bool_dict=True` |

```python
rows = db.select("t_user", conditions={"age": {"$gt": 18}},
                 order={"age": False}, fields=["id", "name"], limit=10)

cols = db.select("t_user", fields=["name"], bool_dict=True)
# {"name": ["张三", "李四"]}
```

`fields` 中普通列名会自动加双引号；`COUNT(*)`、`now()`、`CASE ...` 等表达式原样保留。

#### `paginate(tablename="", conditions=None, fields=None, order=None, page=1, page_size=100) -> (List[dict], int)`

返回 `(当前页数据, 总条数)`。

```python
data, total = db.paginate("t_user", conditions={"age": {"$gte": 18}},
                          order={"id": True}, page=2, page_size=20)
```

#### `join(main_table, joins, conditions=None, fields=None, order=None, limit=None, offset=None, bool_dict=False, **kwargs)`

`joins` 为 `[(表名, 别名, JoinType, {主表字段: 连接表字段})]`；`fields` 为 `{表别名: [列名...]}`。

```python
from hzgt.tools import JoinType

rows = db.join("t_user", [("t_order", "o", JoinType.LEFT, {"id": "user_id"})],
               fields={"t0": ["id", "name"], "o": ["amount"]})
```

### 5.3 建表 / 删表

#### `create_table(tablename, attr_dict, primary_key=None, bool_id=True, bool_autoselect=True, **kwargs) -> None`

```python
# 自动生成 id SERIAL 主键
db.create_table("t_user", {"name": "VARCHAR(64)", "age": "INT"})

# 自己定义 id（整数类型会补 GENERATED BY DEFAULT AS IDENTITY）
db.create_table("t_log", {"id": "BIGINT", "msg": "TEXT"}, primary_key=["id"])

# 不自动加 id
db.create_table("t_tag", {"code": "TEXT", "name": "TEXT"},
                primary_key=["code"], bool_id=False)

# 索引
db.create_table("t_item", {"name": "TEXT"},
                indices=[{"columns": ["name"], "unique": True}])
```

其他 `kwargs`：`foreign_keys={列: {table, column, on_delete, on_update}}`。
建表成功后默认自动 `select_table(tablename)`。

#### `drop_table(tablename="", if_exists=True) -> None`

### 5.4 元数据

| 方法 | 返回 |
|---|---|
| `get_tables(dbname="")` | 指定 schema（默认当前）的表名列表 |
| `table_exists(tablename)` | bool |
| `get_columns(tablename)` | 列名列表（按定义顺序） |
| `select_db(schema)` | 切换 schema |
| `get_curdb()` / `get_curtable()` | 当前 schema / 当前表 |
| `select_table(tablename)` | 记录当前表 |

### 5.5 原生 SQL

| 方法 | 返回 |
|---|---|
| `execute(sql, args=None)` | 查询 / `RETURNING`：`List[dict]`；写入 / DDL：影响行数 int |
| `executemany(sql, args_list)` | 影响行数；空列表返回 `None` |

```python
rows = db.execute("SELECT * FROM t_user WHERE age > %s", (18,))
affected = db.execute("UPDATE t_user SET age = %s WHERE id = %s", (21, 1))
```

### 5.6 历史记录

历史字段与 Mysqlop 相同：`id, sql, params, execution_time, duration, status, affected_rows, result_count, error_message, database, table, operation_type, user_tag`。其中 `database` 为当前 schema。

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
db.export_sql_history("logs/pg_history.json")
```

---

## 6. 异常

| 场景 | 异常 |
|---|---|
| 驱动未安装 | `SQLExecutionError`（含安装命令提示） |
| 连接失败 / 执行失败 | `SQLExecutionError`（`RuntimeError` 子类） |
| `transaction()` 内异常 | `SQLExecutionError`（原异常在 `__cause__`） |
| 表名 / schema / 参数非法 | `ValueError` |
| `attr_dict` 不是字典 | `TypeError` |
| 未选择表却调用 `get_curtable()` | `RuntimeError` |

`apply()` 默认捕获为 `{"ok": False, "error": "..."}`。

---

## 7. 与 Mysqlop 的差异

| 项目 | Mysqlop | Pgop |
|---|---|---|
| 命名空间 | `select_db(数据库)` | `select_db(schema)`；数据库在连接时固定 |
| 自增主键 | `INT AUTO_INCREMENT` | `SERIAL` / `GENERATED BY DEFAULT AS IDENTITY` |
| 插入返回 ID | `LAST_INSERT_ID()` | `RETURNING "id"` |
| 冲突更新 | `ON DUPLICATE KEY UPDATE` | `ON CONFLICT (...) DO UPDATE` |
| 流式查询 | 支持 `stream=True` | 暂未提供；用 `limit/offset` 或 `paginate` |
| 连接池 | `pool_size` 生效 | `pool_size` 仅保留参数，当前复用单条持久连接 |
| 占位符 | `%s` | `%s` |

除上表外，构造参数、`from_dict/from_json/open`、`apply` 的动作集合与返回结构、CRUD / upsert / 建删表 / 批量 / 分页 / 事务 / 历史均与 `Mysqlop` 保持一致。

---

## 8. 内部结构（不影响调用）

| 协作者 | 职责 |
|---|---|
| `PGAdapter` | 懒加载驱动、建连、执行、字典化结果 |
| `PGQueryBuilder` | 标识符转义、条件、CRUD / 建表 / upsert / join 的 SQL 生成 |
| `_PGState` | 连接、当前 schema / 表、事务与 SAVEPOINT 栈 |
| `_PGHistoryManager` | 历史写入、统计、导入导出 |
| `_PGConnectionManager` | 连接、重试、提交 / 回滚、嵌套 `transaction()` |
| `_PGExecutor` | 单条 / 批量执行、自动提交、历史记录 |

`Pgop` 是唯一对外入口，组合并委托上述协作者。
