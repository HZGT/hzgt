# -*- coding: utf-8 -*-
"""PostgreSQL 操作类与 SQL 构建器。

``Pgop`` 与 :class:`hzgt.tools.SQL.MYSQL.Mysqlop` 保持一致的对外风格：
构造、``from_dict/from_json/open``、``apply(spec)``、字典式增删改查、
upsert、建删表、批量插入、分页、事务与 SQL 历史记录。

驱动采用懒加载：模块导入时不会 import ``psycopg`` / ``psycopg2``，
因此环境里没装驱动也不会让 ``import hzgt`` 失败；真正连接时才给出明确的
安装提示。优先使用 psycopg（v3），回退到 psycopg2。
"""

import re
import time
from contextlib import contextmanager
from datetime import datetime
from logging import Logger
from typing import Any, Dict, List, Optional, Tuple, Union

from .sqlcore import SQLutilop, QueryBuilder, DBAdapter, JoinType
from .sqlcore.conditions import build_where_clause
from .sqlcore.spec import apply_spec
from .sqlcore.constants import AVAILABLE_OPERATORS_UPPER
from .sqlcore.sqlhistory import (SQLHistory, SQLHistoryRecord, SQLHistoryManager,
                                 print_history_summary)
from .._dictutil import load_spec, ok, error, count_rows, select_section
from ...core.log import set_log
from ...exceptions import SQLExecutionError

__all__ = ["Pgop", "PGAdapter", "PGQueryBuilder"]

# 驱动缓存：值形如 ("psycopg", module) 或 ("psycopg2", module)。
# 导入失败不缓存，便于同一进程内安装驱动后重试。
_DRIVER_CACHE: Optional[Tuple[str, Any]] = None

_READ_SQL_PREFIXES = ('SELECT', 'WITH', 'EXPLAIN', 'SHOW', 'VALUES')

# PostgreSQL 中可作为自增 id 的整数类型
_INT_TYPES = {'INT', 'INTEGER', 'BIGINT', 'SMALLINT',
              'SERIAL', 'BIGSERIAL', 'SMALLSERIAL'}


def _load_driver() -> Tuple[str, Any]:
    """懒加载 PostgreSQL 驱动，优先 psycopg(v3)，回退 psycopg2。

    Returns:
        ``(驱动名, 模块对象)``。

    Raises:
        SQLExecutionError: 两种驱动都未安装时，给出明确的安装命令。
    """
    global _DRIVER_CACHE
    if _DRIVER_CACHE is not None:
        return _DRIVER_CACHE

    try:
        import psycopg  # type: ignore
        _DRIVER_CACHE = ("psycopg", psycopg)
        return _DRIVER_CACHE
    except ImportError:
        pass

    try:
        import psycopg2  # type: ignore
        _DRIVER_CACHE = ("psycopg2", psycopg2)
        return _DRIVER_CACHE
    except ImportError as exc:
        raise SQLExecutionError(
            "未检测到 PostgreSQL 驱动，请先安装："
            "pip install \"psycopg[binary]>=3.1\" 或 pip install psycopg2-binary"
        ) from exc


def _rows_to_dicts(cursor) -> List[Dict[str, Any]]:
    """把 DB-API 游标结果转换为字典列表（兼容 psycopg / psycopg2）。"""
    if cursor.description is None:
        return []
    columns = [desc[0] for desc in cursor.description]
    return [dict(zip(columns, row)) for row in cursor.fetchall()]


class PGAdapter(DBAdapter):
    """PostgreSQL 数据库适配器实现（驱动懒加载）。"""

    def __init__(self, host: str, port: int, user: str, passwd: str,
                 database: Optional[str] = None, schema: str = "public",
                 connect_timeout: int = 10, logger: Optional[Logger] = None):
        """
        初始化 PostgreSQL 适配器

        Args:
            host: 数据库地址
            port: 端口
            user: 用户名
            passwd: 密码
            database: 数据库名
            schema: 默认 schema（会设置 ``search_path``）
            connect_timeout: 连接超时秒数
            logger: 日志记录器
        """
        self.config = {
            "host": str(host),
            "port": int(port),
            "user": str(user),
            "password": str(passwd),
            "dbname": database,
            "connect_timeout": int(connect_timeout),
        }
        self.schema = schema or "public"
        self.logger = logger

    def get_connection(self):
        """建立一条 PostgreSQL 连接（此时才加载驱动）。

        Raises:
            SQLExecutionError: 驱动缺失或连接失败。
        """
        _, driver = _load_driver()
        try:
            connection = driver.connect(**self.config)
            connection.autocommit = False
            # psycopg2 的 dialect 需要显式设置编码；psycopg3 默认 UTF-8
            try:
                connection.set_client_encoding("UTF8")
            except Exception:
                pass
            if self.schema and self.schema != "public":
                self._set_search_path(connection, self.schema)
            if self.logger:
                self.logger.debug("PostgreSQL数据库连接已建立")
            return connection
        except SQLExecutionError:
            raise
        except Exception as e:
            if self.logger:
                self.logger.error(f"PostgreSQL连接失败: {e}")
            raise SQLExecutionError(f"PostgreSQL数据库连接失败: {e}") from e

    @staticmethod
    def _set_search_path(connection, schema: str) -> None:
        """设置连接的 ``search_path``（schema 名使用双引号转义）。"""
        safe_schema = PGQueryBuilder.escape_identifier(schema)
        cursor = connection.cursor()
        try:
            cursor.execute(f"SET search_path TO {safe_schema}, public")
            connection.commit()
        finally:
            cursor.close()

    def close_connection(self, connection) -> None:
        """关闭数据库连接；已关闭时静默返回。"""
        if not connection:
            return
        try:
            connection.close()
        except Exception:
            pass
        if self.logger:
            self.logger.debug("PostgreSQL数据库连接已关闭")

    def execute_query(self, connection, sql: str,
                      params: Any = None) -> Tuple[List[Dict[str, Any]], int]:
        """
        执行查询并返回结果

        Args:
            connection: 数据库连接
            sql: SQL语句
            params: 参数

        Returns:
            (结果集, 影响行数)

        Raises:
            SQLExecutionError: 执行失败
        """
        cursor = None
        try:
            cursor = connection.cursor()
            cursor.execute(sql, params or None)
            results = _rows_to_dicts(cursor)
            return results, cursor.rowcount if cursor.description is None else len(results)
        except Exception as e:
            if self.logger:
                self.logger.error(f"执行SQL失败: {sql} | 参数: {params} | 错误: {e}")
            raise SQLExecutionError(e) from e
        finally:
            if cursor:
                cursor.close()

    def get_last_insert_id(self, connection, table_name: str = None) -> Any:
        """获取最后插入的 ID（PostgreSQL 推荐用 ``RETURNING``）。"""
        cursor = None
        try:
            cursor = connection.cursor()
            cursor.execute("SELECT lastval()")
            row = cursor.fetchone()
            return row[0] if row else None
        except Exception:
            return None
        finally:
            if cursor:
                cursor.close()

    def get_placeholder_style(self) -> str:
        """获取参数占位符样式。"""
        return "%s"

    @staticmethod
    def format_table_creation(tablename: str,
                              columns: Dict[str, Dict[str, str]],
                              primary_keys: List[str],
                              **kwargs) -> str:
        """格式化建表语句（简单封装，实际建表走 :class:`PGQueryBuilder`）。"""
        column_defs = []
        for column, details in columns.items():
            if isinstance(details, str):
                column_defs.append(f'"{column}" {details}')
            else:
                type_def = details.get("type", "TEXT")
                constraint = details.get("constraint", "")
                column_defs.append(f'"{column}" {type_def} {constraint}'.strip())

        if primary_keys:
            pk_cols = ", ".join(f'"{pk}"' for pk in primary_keys)
            column_defs.append(f"PRIMARY KEY ({pk_cols})")

        prefix = "IF NOT EXISTS " if kwargs.get("if_not_exists", True) else ""
        return (f'CREATE TABLE {prefix}"{tablename}" (\n'
                f'  {",  ".join(column_defs)}\n)')


class PGQueryBuilder(QueryBuilder):
    """PostgreSQL 查询构建器实现。

    标识符统一用双引号转义；字段/排序项若明显是表达式（含括号、空格、
    运算符）则原样保留，便于 ``COUNT(*)``、``now()`` 等写法。
    """

    def __init__(self, logger: Optional[Logger] = None):
        self.logger = logger

    @staticmethod
    def escape_identifier(identifier: str) -> str:
        """转义标识符（表名、列名）。"""
        return '"' + str(identifier).replace('"', '""') + '"'

    @classmethod
    def _escape_field(cls, field: str) -> str:
        """转义单个字段：普通标识符加引号，表达式原样保留。"""
        field = field.strip()
        if field == "*":
            return "*"
        if field.startswith('"') and field.endswith('"'):
            return field
        if re.match(r'^[A-Za-z_][A-Za-z0-9_]*$', field):
            return cls.escape_identifier(field)
        # table.column 形式
        if re.match(r'^[A-Za-z_][A-Za-z0-9_]*\.[A-Za-z_][A-Za-z0-9_]*$', field):
            table, column = field.split('.', 1)
            return f"{cls.escape_identifier(table)}.{cls.escape_identifier(column)}"
        # 聚合函数、CASE、子查询等表达式保持原样
        return field

    def _build_where_clause(self, conditions: Optional[Dict]) -> Tuple[str, List]:
        """构建 WHERE 子句和参数（复用 sqlcore.conditions 的共享实现）。"""
        return build_where_clause(conditions, self._escape_field, "%s")

    def build_select(self, tablename: str, fields: Optional[List[str]] = None,
                     conditions: Optional[Dict] = None,
                     order: Optional[Dict[str, bool]] = None,
                     group_by: Optional[List[str]] = None,
                     having: Optional[Dict] = None,
                     limit: Optional[int] = None,
                     offset: Optional[int] = None,
                     **kwargs) -> Tuple[str, List]:
        """构建 SELECT 语句。"""
        safe_table = self.escape_identifier(tablename)
        fields_str = ", ".join(self._escape_field(f) for f in fields) if fields else "*"
        sql = f"SELECT {fields_str} FROM {safe_table}"
        params: List[Any] = []

        where_clause, where_params = self._build_where_clause(conditions)
        if where_clause:
            sql += f" WHERE {where_clause}"
            params.extend(where_params)

        if group_by:
            sql += " GROUP BY " + ", ".join(self._escape_field(g) for g in group_by)
            if having:
                having_clause, having_params = self._build_where_clause(having)
                if having_clause:
                    sql += f" HAVING {having_clause}"
                    params.extend(having_params)

        if order:
            order_parts = []
            for col, asc in order.items():
                direction = "ASC" if asc else "DESC"
                order_parts.append(f"{self._escape_field(col)} {direction}")
            if order_parts:
                sql += f" ORDER BY {', '.join(order_parts)}"

        if limit is not None:
            sql += " LIMIT %s"
            params.append(int(limit))
            if offset is not None:
                sql += " OFFSET %s"
                params.append(int(offset))

        return sql, params

    def build_insert(self, tablename: str,
                     data: Union[Dict[str, Any], List[Dict[str, Any]]],
                     returning: Optional[str] = None,
                     ignore_duplicates: bool = False,
                     **kwargs) -> Tuple[str, List]:
        """构建 INSERT 语句（支持多行、``ON CONFLICT DO NOTHING``、``RETURNING``）。"""
        records = data if isinstance(data, list) else [data]
        if not records:
            raise ValueError("没有数据可插入")

        fields = list(records[0].keys())
        first_keys = set(fields)
        for record in records:
            if set(record.keys()) != first_keys:
                raise ValueError("批量插入的记录字段(键)必须完全一致")

        safe_table = self.escape_identifier(tablename)
        fields_str = ", ".join(self.escape_identifier(f) for f in fields)
        row_placeholder = "(" + ", ".join(["%s"] * len(fields)) + ")"
        placeholders = ", ".join([row_placeholder] * len(records))
        params = [record.get(field) for record in records for field in fields]

        sql = f"INSERT INTO {safe_table} ({fields_str}) VALUES {placeholders}"
        if ignore_duplicates:
            sql += " ON CONFLICT DO NOTHING"
        if returning:
            sql += f" RETURNING {self._escape_field(returning)}"
        return sql, params

    def build_update(self, tablename: str, update_values: Dict[str, Any],
                     conditions: Optional[Dict] = None, **kwargs) -> Tuple[str, List]:
        """构建 UPDATE 语句。"""
        if not update_values:
            raise ValueError("没有要更新的数据")

        safe_table = self.escape_identifier(tablename)
        set_parts = []
        params = []
        for field, value in update_values.items():
            set_parts.append(f"{self.escape_identifier(field)} = %s")
            params.append(value)

        sql = f"UPDATE {safe_table} SET {', '.join(set_parts)}"
        where_clause, where_params = self._build_where_clause(conditions)
        if where_clause:
            sql += f" WHERE {where_clause}"
            params.extend(where_params)
        return sql, params

    def build_delete(self, tablename: str,
                     conditions: Optional[Dict] = None, **kwargs) -> Tuple[str, List]:
        """构建 DELETE 语句。"""
        safe_table = self.escape_identifier(tablename)
        sql = f"DELETE FROM {safe_table}"
        where_clause, where_params = self._build_where_clause(conditions)
        if where_clause:
            sql += f" WHERE {where_clause}"
        return sql, where_params

    def build_create_table(self, tablename: str, schema: Dict[str, Any],
                           primary_key: Optional[List[str]] = None,
                           if_not_exists: bool = True,
                           **kwargs) -> Tuple[str, List[str]]:
        """构建 CREATE TABLE 及附带的 CREATE INDEX 语句。"""
        if not re.match(r'^[a-zA-Z0-9_]+$', tablename):
            raise ValueError("表名只能包含字母、数字和下划线")

        safe_table = self.escape_identifier(tablename)
        column_defs = []
        for column, details in schema.items():
            if isinstance(details, str):
                column_defs.append(f"{self.escape_identifier(column)} {details}")
            elif isinstance(details, dict):
                col_type = details.get("type", "TEXT")
                constraint = details.get("constraint", "")
                column_defs.append(
                    f"{self.escape_identifier(column)} {col_type} {constraint}".strip())

        if primary_key:
            pk_cols = ", ".join(self.escape_identifier(pk) for pk in primary_key)
            column_defs.append(f"PRIMARY KEY ({pk_cols})")

        for fk_col, fk_def in kwargs.get("foreign_keys", {}).items():
            ref_table = fk_def.get("table")
            ref_col = fk_def.get("column", "id")
            on_delete = fk_def.get("on_delete", "CASCADE")
            on_update = fk_def.get("on_update", "CASCADE")
            column_defs.append(
                f"FOREIGN KEY ({self.escape_identifier(fk_col)}) "
                f"REFERENCES {self.escape_identifier(ref_table)}"
                f"({self.escape_identifier(ref_col)}) "
                f"ON DELETE {on_delete} ON UPDATE {on_update}")

        prefix = "IF NOT EXISTS " if if_not_exists else ""
        sql = (f"CREATE TABLE {prefix}{safe_table} (\n"
               f"  {',  '.join(column_defs)}\n)")

        index_sqls = []
        for idx in kwargs.get("indices", []):
            if not isinstance(idx, dict):
                continue
            idx_cols = idx.get("columns", [])
            if not idx_cols:
                continue
            idx_name = idx.get("name") or f"idx_{tablename}_{'_'.join(idx_cols)}"
            unique = "UNIQUE " if idx.get("unique", False) else ""
            cols_str = ", ".join(self.escape_identifier(c) for c in idx_cols)
            index_sqls.append(
                f"CREATE {unique}INDEX IF NOT EXISTS "
                f"{self.escape_identifier(idx_name)} ON {safe_table}({cols_str})")

        return sql, index_sqls

    def build_drop_table(self, tablename: str, if_exists: bool = True) -> str:
        """构建 DROP TABLE 语句。"""
        safe_table = self.escape_identifier(tablename)
        return f"DROP TABLE {'IF EXISTS ' if if_exists else ''}{safe_table}"

    def build_join(self, main_table: str,
                   joins: List[Tuple[str, str, JoinType, Dict[str, str]]],
                   fields: Optional[Dict[str, List[str]]] = None,
                   conditions: Optional[Dict] = None,
                   order: Optional[Dict[str, bool]] = None,
                   limit: Optional[int] = None,
                   offset: Optional[int] = None,
                   **kwargs) -> Tuple[str, List]:
        """构建连接查询语句（与 SQLite / MySQL 的 ``joins`` 结构一致）。"""
        main_alias = kwargs.get("main_alias", "t0")
        from_clause = f"{self.escape_identifier(main_table)} AS {main_alias}"

        join_clauses = []
        for table, alias, join_type, join_conds in joins:
            safe_table = self.escape_identifier(table)
            conditions_str = " AND ".join(
                f"{main_alias}.{self.escape_identifier(main_col)} = "
                f"{alias}.{self.escape_identifier(join_col)}"
                for main_col, join_col in join_conds.items())
            join_clauses.append(
                f"{join_type.value} {safe_table} AS {alias} ON {conditions_str}")

        select_fields = []
        if fields:
            for table_alias, cols in fields.items():
                for col in cols:
                    select_fields.append(
                        f"{table_alias}.{self.escape_identifier(col)} "
                        f"AS {self.escape_identifier(f'{table_alias}_{col}')}")
        else:
            select_fields.append(f"{main_alias}.*")
            for _, alias, _, _ in joins:
                select_fields.append(f"{alias}.*")

        sql = (f"SELECT {', '.join(select_fields)} FROM {from_clause} "
               f"{' '.join(join_clauses)}")
        params: List[Any] = []

        where_clause, where_params = self._build_where_clause(conditions)
        if where_clause:
            sql += f" WHERE {where_clause}"
            params.extend(where_params)

        if order:
            order_parts = []
            for col, asc in order.items():
                direction = "ASC" if asc else "DESC"
                if "." in col:
                    order_parts.append(f"{col} {direction}")
                else:
                    order_parts.append(
                        f"{main_alias}.{self.escape_identifier(col)} {direction}")
            if order_parts:
                sql += f" ORDER BY {', '.join(order_parts)}"

        if limit is not None:
            sql += " LIMIT %s"
            params.append(int(limit))
            if offset is not None:
                sql += " OFFSET %s"
                params.append(int(offset))

        return sql, params

    def build_upsert(self, tablename: str, record: Dict[str, Any],
                     unique_fields: List[str], **kwargs) -> Tuple[str, List]:
        """构建 ``INSERT ... ON CONFLICT (...) DO UPDATE`` 语句。"""
        if not unique_fields:
            raise ValueError("必须提供至少一个唯一字段进行upsert操作")

        sql, params = self.build_insert(tablename, record, **kwargs)
        conflict_cols = ", ".join(
            self.escape_identifier(col) for col in unique_fields)
        updates = [field for field in record if field not in unique_fields]
        if updates:
            set_parts = ", ".join(
                f"{self.escape_identifier(field)} = EXCLUDED.{self.escape_identifier(field)}"
                for field in updates)
            sql += f" ON CONFLICT ({conflict_cols}) DO UPDATE SET {set_parts}"
        else:
            sql += f" ON CONFLICT ({conflict_cols}) DO NOTHING"
        return sql, params


class _PGState:
    """``Pgop`` 与各协作者共享的可变运行状态。"""

    def __init__(self, database: Optional[str], schema: str):
        self.database = database
        # 与 Mysqlop 对齐：selected_db 表示当前 schema
        self.selected_db = schema or "public"
        self.selected_table: Optional[str] = None
        self.connection: Any = None
        self.in_transaction: bool = False
        self.transaction_level: int = 0
        # 嵌套事务使用的 SAVEPOINT 名称栈
        self.savepoints: List[str] = []


class _PGHistoryManager(SQLHistoryManager):
    """PostgreSQL 历史记录协作类（通用实现的方言别名）。"""

class _PGConnectionManager:
    """PostgreSQL 连接与事务协作类（含嵌套 SAVEPOINT）。"""

    def __init__(self, adapter: PGAdapter, state: _PGState,
                 history: _PGHistoryManager, logger: Optional[Logger],
                 autoreconnect: bool = True, reconnect_retries: int = 3):
        self._adapter = adapter
        self._state = state
        self._history = history
        self._logger = logger
        self._autoreconnect = autoreconnect
        self._reconnect_retries = reconnect_retries

    def _is_closed(self) -> bool:
        """当前连接是否已关闭 / 不可用。"""
        return self._state.connection is None or bool(
            getattr(self._state.connection, "closed", False))

    def connect(self) -> None:
        """建立数据库连接；失败按 ``reconnect_retries`` 重试。"""
        for attempt in range(1, self._reconnect_retries + 1):
            try:
                if self._state.connection is not None:
                    self.close()
                self._state.connection = self._adapter.get_connection()
                self._history.record(
                    sql=(f"-- CONNECT: postgresql://"
                         f"{self._adapter.config['user']}@"
                         f"{self._adapter.config['host']}:"
                         f"{self._adapter.config['port']}/"
                         f"{self._adapter.config['dbname'] or ''}"),
                    params={**{k: v for k, v in self._adapter.config.items()
                               if k != "password"},
                            "password": "***"},
                    user_tag="数据库连接",
                )
                self._logger.info(
                    f"PostgreSQL连接成功(数据库: {self._adapter.config['dbname']}, "
                    f"schema: {self._state.selected_db})")
                return
            except Exception as e:
                self._logger.error(
                    f"连接失败(尝试 {attempt}/{self._reconnect_retries}): {e}")
                if attempt == self._reconnect_retries:
                    self._history.record(
                        sql="-- CONNECT FAILED", status=_ERROR_STATUS(),
                        error_message=str(e), user_tag="数据库连接失败")
                    raise SQLExecutionError(
                        f"PostgreSQL连接失败, 重试{self._reconnect_retries}次后仍不可用: {e}"
                    ) from e
                time.sleep(min(attempt, 3))

    def start(self) -> None:
        """``connect`` 的别名。"""
        self.connect()

    def ensure_connection(self) -> None:
        """确保连接可用；已断开且允许自动重连时重连。"""
        if self._is_closed():
            if self._state.connection is None or self._autoreconnect:
                self.connect()
                return
            raise RuntimeError("数据库连接已断开，且未启用自动重连")

    def close(self) -> None:
        """关闭连接；有未提交事务时先回滚。"""
        connection = self._state.connection
        if connection is None:
            return
        try:
            if self._state.in_transaction:
                self.rollback()
            self._history.record(sql="-- DISCONNECT", user_tag="数据库断开连接")
        finally:
            self._adapter.close_connection(connection)
            self._state.connection = None
            self._state.in_transaction = False
            self._state.transaction_level = 0
            self._state.savepoints.clear()

    def disconnect(self) -> None:
        """``close`` 的别名。"""
        self.close()

    def commit(self) -> None:
        """提交事务并结束事务状态。"""
        connection = self._state.connection
        if connection is None:
            return
        connection.commit()
        if self._state.in_transaction:
            self._state.in_transaction = False
            self._state.transaction_level = 0
            self._state.savepoints.clear()
            self._history.record(sql="COMMIT TRANSACTION", user_tag="事务提交")

    def rollback(self) -> None:
        """回滚事务并结束事务状态。"""
        connection = self._state.connection
        if connection is None:
            return
        connection.rollback()
        if self._state.in_transaction:
            self._state.in_transaction = False
            self._state.transaction_level = 0
            self._state.savepoints.clear()
            self._history.record(sql="ROLLBACK TRANSACTION", user_tag="事务回滚")

    def begin_transaction(self) -> None:
        """开始事务；已在事务中时创建 SAVEPOINT 实现嵌套。"""
        self.ensure_connection()
        if self._state.in_transaction:
            self._state.transaction_level += 1
            name = f"sp_{self._state.transaction_level}"
            self._exec_raw(f"SAVEPOINT {name}")
            self._state.savepoints.append(name)
            return
        self._exec_raw("BEGIN")
        self._state.in_transaction = True
        self._state.transaction_level = 1

    def end_transaction(self, commit: bool = True) -> None:
        """结束事务；内层释放 / 回滚 SAVEPOINT，最外层真正提交 / 回滚。"""
        if not self._state.in_transaction:
            return

        self._state.transaction_level = max(0, self._state.transaction_level - 1)
        if self._state.transaction_level > 0:
            name = self._state.savepoints.pop()
            if commit:
                self._exec_raw(f"RELEASE SAVEPOINT {name}")
            else:
                self._exec_raw(f"ROLLBACK TO SAVEPOINT {name}")
                self._exec_raw(f"RELEASE SAVEPOINT {name}")
            return

        if commit:
            self.commit()
        else:
            self.rollback()

    @contextmanager
    def transaction(self):
        """事务上下文管理器，异常时回滚并包装为 ``SQLExecutionError``。"""
        self.begin_transaction()
        try:
            yield
        except Exception as e:
            self.end_transaction(commit=False)
            raise SQLExecutionError(e) from e
        else:
            self.end_transaction(commit=True)

    def _exec_raw(self, sql: str) -> None:
        """执行事务控制语句（BEGIN / SAVEPOINT 等）。"""
        cursor = self._state.connection.cursor()
        try:
            cursor.execute(sql)
        finally:
            cursor.close()

    def safe_rollback(self) -> None:
        """非事务模式下失败时回滚；连接已断开则跳过。"""
        if self._state.in_transaction or self._state.connection is None:
            return
        try:
            self._state.connection.rollback()
        except Exception:
            pass


def _ERROR_STATUS():
    """延迟导入错误状态，避免模块顶部额外依赖。"""
    from .sqlcore import SQLExecutionStatus
    return SQLExecutionStatus.ERROR


class _PGExecutor:
    """PostgreSQL 底层语句执行协作类（自动提交与历史记录）。"""

    def __init__(self, adapter: PGAdapter, state: _PGState,
                 history: _PGHistoryManager, connection: _PGConnectionManager,
                 logger: Optional[Logger], autoreconnect: bool = True):
        self._adapter = adapter
        self._state = state
        self._history = history
        self._conn = connection
        self._logger = logger
        self._autoreconnect = autoreconnect

    def execute_sql(self, sql: str, args: Optional[Union[tuple, dict, list]] = None,
                    user_tag: Optional[str] = None,
                    return_affected: bool = False) -> Any:
        """执行任意 SQL。

        非事务模式下成功后自动提交；读取 / ``RETURNING`` 返回字典列表，
        其余返回影响行数。

        Raises:
            SQLExecutionError: 执行失败。
        """
        from .sqlcore import SQLExecutionStatus

        start_time = time.time()
        for attempt in range(2):
            self._conn.ensure_connection()
            cursor = None
            try:
                cursor = self._state.connection.cursor()
                cursor.execute(sql, args or None)
                rows = _rows_to_dicts(cursor)
                has_result = cursor.description is not None
                affected = len(rows) if has_result else cursor.rowcount

                if not self._state.in_transaction:
                    self._state.connection.commit()

                self._history.record_result(
                    sql=sql, params=args, start_time=start_time,
                    status=SQLExecutionStatus.SUCCESS,
                    affected_rows=None if has_result else affected,
                    result_count=len(rows) if has_result else None,
                    user_tag=user_tag,
                )

                if return_affected:
                    return affected
                return rows if has_result else affected
            except Exception as e:
                # 连接类错误且允许自动重连时，重连后重试一次
                if (attempt == 0 and self._autoreconnect
                        and not self._state.in_transaction
                        and bool(getattr(self._state.connection, "closed", False))):
                    self._logger.warning(f"执行SQL失败, 尝试重新连接: {e}")
                    self._conn.connect()
                    continue

                self._conn.safe_rollback()
                self._logger.error(f"执行SQL失败: {sql} | 参数: {args} | 错误: {e}")
                self._history.record_result(
                    sql=sql, params=args, start_time=start_time,
                    status=SQLExecutionStatus.ERROR, error_message=str(e),
                    user_tag=user_tag,
                )
                raise SQLExecutionError(e) from e
            finally:
                if cursor:
                    cursor.close()

    def query_sql(self, sql: str, args: Optional[Union[tuple, dict, list]] = None,
                  bool_dict: bool = False,
                  user_tag: Optional[str] = None) -> Union[List[Dict[str, Any]], Dict[str, Any]]:
        """执行查询，返回 ``List[dict]`` 或列式字典。"""
        rows = self.execute_sql(sql, args, user_tag=user_tag)
        # execute_sql 已记录成功 / 失败历史；这里只处理形状
        if not isinstance(rows, list):
            raise SQLExecutionError(
                f"查询未返回结果集: {sql} | 影响行数: {rows}")

        if bool_dict:
            if not rows:
                return {}
            return {key: [item[key] for item in rows] for key in rows[0]}
        return rows

    def query_one(self, sql: str, args: Optional[Union[tuple, dict, list]] = None,
                  user_tag: Optional[str] = None) -> Optional[Dict[str, Any]]:
        """执行查询并返回第一行；无结果时返回 ``None``。"""
        rows = self.query_sql(sql, args, user_tag=user_tag)
        return rows[0] if rows else None

    def executemany_sql(self, sql: str, args_list: List[Union[tuple, dict]],
                        user_tag: Optional[str] = None) -> Any:
        """批量执行 SQL，返回影响行数；空列表返回 ``None``。"""
        from .sqlcore import SQLExecutionStatus

        if not args_list:
            return None

        start_time = time.time()
        self._conn.ensure_connection()
        cursor = None
        try:
            cursor = self._state.connection.cursor()
            cursor.executemany(sql, args_list)
            affected = cursor.rowcount
            if not self._state.in_transaction:
                self._state.connection.commit()

            self._history.record_result(
                sql=sql, params=f"批量执行 {len(args_list)} 条记录",
                start_time=start_time, status=SQLExecutionStatus.SUCCESS,
                affected_rows=affected, user_tag=user_tag,
            )
            return affected
        except Exception as e:
            self._conn.safe_rollback()
            self._logger.error(f"执行批量SQL失败: {sql} | 错误: {e}")
            self._history.record_result(
                sql=sql, params=f"批量执行 {len(args_list)} 条记录",
                start_time=start_time, status=SQLExecutionStatus.ERROR,
                error_message=str(e), user_tag=user_tag,
            )
            raise SQLExecutionError(e) from e
        finally:
            if cursor:
                cursor.close()


class Pgop(SQLutilop):
    """PostgreSQL 操作工具，对外入口与 ``Mysqlop`` 对齐。

    既可以直接调用 ``select/insert/update/delete`` 等方法，也可以用
    :meth:`apply` 以字典 / JSON 描述一次操作。驱动在首次连接时才加载，
    未安装驱动不会影响 ``import hzgt``。

    Args:
        host: 数据库地址。
        port: 端口。
        user: 用户名。
        passwd: 密码。
        database: 数据库名。
        charset: 客户端编码（保留参数，连接后统一 UTF-8）。
        logger: 日志记录器。
        autoreconnect: 连接断开时是否自动重连。
        reconnect_retries: ``connect`` 的重试次数。
        pool_size: 为与 ``Mysqlop`` 构造参数对齐而保留，当前复用单条持久连接。
        enable_history: 是否启用 SQL 历史记录。
        history_max_records: 历史记录最大条数。
        history_auto_save: 是否自动落盘。
        history_save_path: 自动落盘路径。
        schema: 默认 schema（会设置 ``search_path``）。
        connect_timeout: 连接超时秒数。
    """

    def __init__(self, host: str = "127.0.0.1", port: int = 5432,
                 user: str = "postgres", passwd: str = "", database: str = None,
                 charset: str = "utf8", logger: Logger = None,
                 autoreconnect: bool = True, reconnect_retries: int = 3,
                 pool_size: int = 5, enable_history: bool = True,
                 history_max_records: int = 100, history_auto_save: bool = False,
                 history_save_path: Optional[str] = None,
                 schema: str = "public", connect_timeout: int = 10):
        super().__init__(logger)

        self.charset = charset
        self.autoreconnect = autoreconnect
        self.reconnect_retries = reconnect_retries
        self.pool_size = pool_size

        self.adapter = PGAdapter(host, port, user, passwd, database,
                                 schema=schema, connect_timeout=connect_timeout,
                                 logger=self.logger)
        self.query_builder = PGQueryBuilder(self.logger)
        self._state = _PGState(database, schema)

        self.enable_history = enable_history
        self._history_manager = _PGHistoryManager(
            state=self._state,
            enabled=lambda: self.enable_history,
            max_records=history_max_records,
            auto_save=history_auto_save,
            save_path=history_save_path,
            logger=self.logger,
        )
        self._conn_manager = _PGConnectionManager(
            adapter=self.adapter,
            state=self._state,
            history=self._history_manager,
            logger=self.logger,
            autoreconnect=autoreconnect,
            reconnect_retries=reconnect_retries,
        )
        self._executor = _PGExecutor(
            adapter=self.adapter,
            state=self._state,
            history=self._history_manager,
            connection=self._conn_manager,
            logger=self.logger,
            autoreconnect=autoreconnect,
        )

        self.logger.info(
            f'PostgreSQL工具初始化完成 host: {host}, port: {port}, '
            f'user: {user}, database: {database}, schema: {schema}')

    def _create_default_logger(self) -> Logger:
        """创建默认日志记录器。"""
        return set_log("hzgt.postgres", fpath="logs", fname="postgres")

    # ------------------ 字典 / JSON 式入口 ------------------
    @classmethod
    def from_dict(cls, cfg: Union[Dict[str, Any], str], connect: bool = False) -> "Pgop":
        """根据字典或 JSON 字符串创建实例。

        用法::

            db = Pgop.from_dict({"host": "127.0.0.1", "port": 5432,
                                 "user": "postgres", "passwd": "123456",
                                 "database": "demo"}, connect=True)
            db.apply({"action": "select", "table": "users",
                      "conditions": {"age": {"$gt": 18}}})

        配置中也允许嵌套在 ``{"postgres": {...}}`` 或 ``{"pg": {...}}`` 下。
        """
        data = load_spec(cfg)
        data = select_section(data, "postgres", "postgresql", "pgsql", "pg")
        op = cls(
            host=data.get("host", "127.0.0.1"),
            port=int(data.get("port", 5432)),
            user=data.get("user", data.get("username", "postgres")),
            passwd=data.get("passwd", data.get("password", "")),
            database=data.get("database", data.get("db")),
            charset=data.get("charset", "utf8"),
            logger=data.get("logger"),
            autoreconnect=data.get("autoreconnect", True),
            reconnect_retries=data.get("reconnect_retries", 3),
            pool_size=data.get("pool_size", 5),
            enable_history=data.get("enable_history", True),
            history_max_records=data.get("history_max_records", 100),
            history_auto_save=data.get("history_auto_save", False),
            history_save_path=data.get("history_save_path"),
            schema=data.get("schema", "public"),
            connect_timeout=data.get("connect_timeout", 10),
        )
        if connect or data.get("connect", False):
            op.connect()
        return op

    @classmethod
    def from_json(cls, text: str, connect: bool = False) -> "Pgop":
        """同 :meth:`from_dict`，显式声明入参为 JSON 字符串。"""
        return cls.from_dict(text, connect=connect)

    @classmethod
    def open(cls, cfg: Union[Dict[str, Any], str]) -> "Pgop":
        """构造并立即建立连接（字典 / JSON）。"""
        return cls.from_dict(cfg, connect=True)

    def apply(self, spec: Union[Dict[str, Any], str], raise_on_error: bool = False) -> Dict[str, Any]:
        """用一条字典 / JSON 完成一次数据库操作，返回统一结构。"""
        return apply_spec(self, spec, raise_on_error, dialect="postgres")

    def __enter__(self):
        """上下文管理器入口。"""
        self.connect()
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        """上下文管理器出口：异常回滚，否则提交（事务中）。"""
        if exc_type is not None:
            self.logger.error(f"发生异常: {exc_val}")
            self.rollback()
        elif self._state.in_transaction:
            self.commit()
        self.close()

    def connect(self) -> None:
        """建立数据库连接（首次调用时加载驱动）。"""
        self._conn_manager.connect()

    def start(self) -> None:
        """``connect`` 的别名。"""
        self._conn_manager.start()

    def close(self) -> None:
        """关闭数据库连接。"""
        self._conn_manager.close()

    def disconnect(self) -> None:
        """``close`` 的别名。"""
        self._conn_manager.disconnect()

    def commit(self) -> None:
        """提交事务。"""
        self._conn_manager.commit()

    def rollback(self) -> None:
        """回滚事务。"""
        self._conn_manager.rollback()

    def _begin_transaction(self) -> None:
        """开始事务（支持嵌套 SAVEPOINT）。"""
        self._conn_manager.begin_transaction()

    def _end_transaction(self, commit: bool = True) -> None:
        """结束事务。"""
        self._conn_manager.end_transaction(commit)

    @contextmanager
    def transaction(self):
        """事务上下文管理器，用法与 ``Mysqlop`` 相同。"""
        with self._conn_manager.transaction():
            yield

    # ------------------ 语句执行 ------------------
    def execute(self, sql: str, args: Optional[Union[tuple, dict, list]] = None) -> Any:
        """执行任意 SQL。

        Returns:
            查询 / ``RETURNING`` 返回字典列表；写入 / DDL 返回影响行数。

        Raises:
            SQLExecutionError: 执行失败。
        """
        return self._executor.execute_sql(sql, args)

    def executemany(self, sql: str, args_list: List[Union[tuple, dict]]) -> Any:
        """批量执行 SQL，返回影响行数；空列表返回 ``None``。"""
        return self._executor.executemany_sql(sql, args_list)

    def _query_sql(self, sql: str, args: Optional[Union[tuple, dict, list]] = None,
                   bool_dict: bool = False) -> Union[List[Dict[str, Any]], Dict[str, Any]]:
        """执行查询并返回结果集。"""
        return self._executor.query_sql(sql, args, bool_dict=bool_dict)

    def _query_one(self, sql: str,
                   args: Optional[Union[tuple, dict, list]] = None) -> Optional[Dict[str, Any]]:
        """查询单条记录。"""
        return self._executor.query_one(sql, args)

    # ------------------ 元数据与库表 ------------------
    def select_db(self, dbname: str) -> None:
        """切换当前 schema（设置 ``search_path`` 并记录历史）。"""
        if not re.match(r'^[A-Za-z_][A-Za-z0-9_]*$', dbname):
            raise ValueError("schema 名只能包含字母、数字和下划线")

        old_schema = self._state.selected_db
        if old_schema == dbname:
            return

        self._conn_manager.ensure_connection()
        safe_schema = self.query_builder.escape_identifier(dbname)
        cursor = self._state.connection.cursor()
        try:
            cursor.execute(f"SET search_path TO {safe_schema}, public")
            if not self._state.in_transaction:
                self._state.connection.commit()
        except Exception as e:
            raise SQLExecutionError(f"无法切换到 schema {dbname}: {e}") from e
        finally:
            cursor.close()

        self._state.selected_db = dbname
        self._history_manager.record(
            sql=f"SET search_path TO {safe_schema}, public",
            params={"from_schema": old_schema, "to_schema": dbname},
            user_tag=f"切换schema从{old_schema}到{dbname}",
        )

    def select_table(self, tablename: str) -> None:
        """记录当前表，供省略 ``tablename`` 的方法使用。"""
        self._state.selected_table = tablename
        self.logger.debug(f"已记录选择表: {tablename}")

    def get_curdb(self) -> str:
        """返回当前 schema 名。"""
        if not self._state.selected_db:
            raise RuntimeError("请先选择 schema")
        return self._state.selected_db

    def get_curtable(self) -> str:
        """返回当前表名；未选择时抛 ``RuntimeError``。"""
        if not self._state.selected_table:
            raise RuntimeError("请先选择表")
        return self._state.selected_table

    def get_tables(self, dbname: str = "") -> List[str]:
        """返回指定 schema（默认当前 schema）的表名列表。"""
        schema = dbname or self._state.selected_db
        if not schema:
            raise ValueError("未选择 schema, 无法获取表名")

        rows = self._executor.query_sql(
            "SELECT table_name FROM information_schema.tables "
            "WHERE table_schema = %s AND table_type = 'BASE TABLE' "
            "ORDER BY table_name",
            (schema,),
            user_tag=f"获取schema{schema}的表",
        )
        return [row["table_name"] for row in rows]

    def table_exists(self, tablename: str) -> bool:
        """判断当前 schema 中是否存在指定表。"""
        if not self._state.selected_db:
            raise ValueError("未选择 schema")

        row = self._executor.query_one(
            "SELECT 1 AS ok FROM information_schema.tables "
            "WHERE table_schema = %s AND table_name = %s",
            (self._state.selected_db, tablename),
            user_tag=f"检查表{tablename}是否存在",
        )
        return row is not None

    def get_columns(self, tablename: str) -> List[str]:
        """返回表的列名列表（按定义顺序）。"""
        tablename = tablename or self._state.selected_table
        if not tablename:
            raise ValueError("未指定表名")

        rows = self._executor.query_sql(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_schema = %s AND table_name = %s "
            "ORDER BY ordinal_position",
            (self._state.selected_db, tablename),
            user_tag=f"获取表{tablename}的列信息",
        )
        return [row["column_name"] for row in rows]

    def create_table(self, tablename: str, attr_dict: Dict[str, str],
                     primary_key: List[str] = None, bool_id: bool = True,
                     bool_autoselect: bool = True, **kwargs) -> None:
        """创建表。

        Args:
            tablename: 表名（仅允许字母、数字、下划线）。
            attr_dict: ``{列名: PostgreSQL 数据类型}``。
            primary_key: 主键列表；``bool_id=True`` 时会补上 ``id``。
            bool_id: 是否自动添加 / 处理自增 ``id`` 列（``SERIAL``）。
            bool_autoselect: 创建后是否 ``select_table``。
            **kwargs: 传给建表构建器的额外参数（indices / foreign_keys 等）。

        Raises:
            ValueError: 表名或列定义不合法。
            TypeError: ``attr_dict`` 不是字典。
            SQLExecutionError: 建表 / 建索引失败。
        """
        if not re.match(r'^[a-zA-Z0-9_]+$', tablename):
            self.logger.error("表名无效, 只能包含字母、数字和下划线")
            raise ValueError("表名只能包含字母、数字和下划线")

        if not isinstance(attr_dict, dict):
            self.logger.error("attr_dict必须为字典类型")
            raise TypeError("attr_dict必须为字典类型")

        primary_key = primary_key.copy() if primary_key else []
        schema: Dict[str, Any] = {}

        if bool_id:
            if 'id' in attr_dict:
                data_type = str(attr_dict['id'])
                base_type = re.match(r'^[A-Za-z]+', data_type.upper()).group()
                if base_type not in _INT_TYPES:
                    self.logger.error(f"ID列的数据类型{data_type}不支持自增")
                    raise ValueError("ID列必须为整数类型以支持自增")
                if 'SERIAL' not in data_type.upper() and 'IDENTITY' not in data_type.upper():
                    data_type = f"{data_type} GENERATED BY DEFAULT AS IDENTITY"
                schema['id'] = data_type
                if 'id' not in primary_key:
                    primary_key.append('id')
                for col, dtype in attr_dict.items():
                    if col != 'id':
                        schema[col] = dtype
            else:
                schema['id'] = "SERIAL"
                if 'id' not in primary_key:
                    primary_key.append('id')
                schema.update(attr_dict)
        else:
            schema = attr_dict.copy()

        sql, index_sqls = self.query_builder.build_create_table(
            tablename=tablename,
            schema=schema,
            primary_key=primary_key,
            if_not_exists=True,
            **kwargs,
        )

        self.logger.debug(f"建表SQL: {sql}")
        self._executor.execute_sql(sql, user_tag=f"创建表{tablename}")
        for index_sql in index_sqls:
            self._executor.execute_sql(index_sql, user_tag=f"为表{tablename}创建索引")
        self.logger.info(f"创建表 {tablename} 成功")
        if bool_autoselect:
            self.select_table(tablename)

    def drop_table(self, tablename: str = '', if_exists: bool = True) -> None:
        """删除表；若删除的是当前表则清除选择。"""
        tablename = tablename or self._state.selected_table
        if not tablename:
            raise ValueError("未指定表名")

        sql = self.query_builder.build_drop_table(tablename, if_exists)
        self._executor.execute_sql(sql, user_tag=f"删除表{tablename}")
        self.logger.info(f"删除表 {tablename} 成功")
        if tablename == self._state.selected_table:
            self._state.selected_table = None

    # ------------------ 数据操作 ------------------
    def insert(self, tablename: str = '',
               record: Union[Dict[str, Any], List[Dict[str, Any]]] = None,
               ignore_duplicates: bool = False, return_id: bool = False,
               **kwargs) -> Any:
        """插入单条或多条记录。

        Args:
            tablename: 表名；省略时使用当前表。
            record: 单条记录字典或记录列表。
            ignore_duplicates: ``True`` 时冲突不报错（``ON CONFLICT DO NOTHING``）。
            return_id: 单条插入时返回 ``RETURNING`` 的自增值。

        Returns:
            ``return_id=True`` 时返回自增 ID，否则返回 ``None``。
        """
        tablename = tablename or self._state.selected_table
        if not tablename:
            raise ValueError("未指定表名")
        if not record:
            self.logger.error("插入数据失败: record 参数不能为空")
            raise ValueError("record 参数不能为空")

        returning = kwargs.pop("returning", None)
        if return_id and not returning:
            returning = "id"

        sql, params = self.query_builder.build_insert(
            tablename=tablename,
            data=record,
            returning=returning,
            ignore_duplicates=ignore_duplicates,
            **kwargs,
        )
        result = self._executor.execute_sql(
            sql, params, user_tag=f"插入数据到表{tablename}")

        self.logger.info(f"成功插入数据到表 {tablename}")
        if return_id:
            if isinstance(result, list) and result:
                # RETURNING 可能返回多行（多行插入），取最后一行的值作为“最后插入 ID”
                return next(iter(result[-1].values()))
            if isinstance(result, int):
                return self.adapter.get_last_insert_id(self._state.connection)
        return None

    def select(self, tablename: str = "", conditions: Dict = None,
               order: Dict[str, bool] = None, fields: List[str] = None,
               group_by: List[str] = None, limit: int = None, offset: int = None,
               bool_dict: bool = False, **kwargs) -> Union[List[Dict[str, Any]], Dict[str, Any]]:
        """查询数据。

        Returns:
            ``bool_dict=True`` 时返回列式字典，否则返回 ``List[dict]``。
        """
        tablename = tablename or self._state.selected_table
        if not tablename:
            raise ValueError("未指定表名")

        sql, params = self.query_builder.build_select(
            tablename=tablename,
            fields=fields,
            conditions=conditions,
            order=order,
            group_by=group_by,
            limit=limit,
            offset=offset,
            **kwargs,
        )
        return self._executor.query_sql(
            sql, params, bool_dict=bool_dict, user_tag=f"查询表{tablename}")

    def update(self, tablename: str = '', update_values: Dict[str, Any] = None,
               conditions: Dict = None, **kwargs) -> int:
        """更新数据，返回影响行数。"""
        tablename = tablename or self._state.selected_table
        if not tablename:
            raise ValueError("未指定表名")
        if not update_values:
            raise ValueError("update_values 不能为空")

        sql, params = self.query_builder.build_update(
            tablename=tablename,
            update_values=update_values,
            conditions=conditions,
            **kwargs,
        )
        affected = self._executor.execute_sql(
            sql, params, user_tag=f"更新表{tablename}", return_affected=True)
        self.logger.info(f"更新表 {tablename} 成功")
        return affected

    def delete(self, tablename: str = '', conditions: Dict = None, **kwargs) -> int:
        """删除数据，返回删除行数。"""
        tablename = tablename or self._state.selected_table
        if not tablename:
            raise ValueError("未指定表名")

        if not conditions:
            self.logger.warning("警告: 正在执行全表删除操作!")

        sql, params = self.query_builder.build_delete(
            tablename=tablename, conditions=conditions, **kwargs)
        affected = self._executor.execute_sql(
            sql, params, user_tag=f"删除表{tablename}数据", return_affected=True)
        self.logger.info(f"从表 {tablename} 删除数据成功")
        return affected

    def paginate(self, tablename: str = "", conditions: Dict = None,
                 fields: List[str] = None, order: Dict[str, bool] = None,
                 page: int = 1, page_size: int = 100
                 ) -> Tuple[List[Dict[str, Any]], int]:
        """分页查询，返回 ``(当前页数据, 总记录数)``。"""
        tablename = tablename or self._state.selected_table
        if not tablename:
            raise ValueError("未指定表名")

        safe_table = self.query_builder.escape_identifier(tablename)
        where_clause, count_params = self.query_builder._build_where_clause(conditions)
        count_sql = f"SELECT COUNT(*) AS total FROM {safe_table}"
        if where_clause:
            count_sql += f" WHERE {where_clause}"

        total_result = self._executor.query_one(
            count_sql, count_params, user_tag="分页查询-计数")
        total = total_result["total"] if total_result else 0
        if total == 0:
            return [], 0

        offset = (page - 1) * page_size
        data = self.select(
            tablename=tablename,
            conditions=conditions,
            fields=fields,
            order=order,
            limit=page_size,
            offset=offset,
        )
        return data, total

    def upsert(self, tablename: str, record: Dict[str, Any],
               unique_fields: List[str], **kwargs) -> bool:
        """存在则更新、不存在则插入（``ON CONFLICT ... DO UPDATE``）。

        Args:
            tablename: 表名；省略时使用当前表。
            record: 记录字典。
            unique_fields: 冲突判定字段（主键或唯一索引列）。
            **kwargs: 其他建 SQL 选项。

        Returns:
            恒为 ``True``。
        """
        tablename = tablename or self._state.selected_table
        if not tablename:
            raise ValueError("未指定表名")
        if not record:
            raise ValueError("record 参数不能为空")

        sql, params = self.query_builder.build_upsert(
            tablename=tablename, record=record, unique_fields=unique_fields,
            **kwargs)
        self._executor.execute_sql(sql, params, user_tag=f"Upsert到表{tablename}")
        self.logger.info(f"Upsert到表 {tablename} 成功")
        return True

    def batch_insert(self, tablename: str, records: List[Dict[str, Any]],
                     size: int = 1000, atomic: bool = True, **kwargs) -> int:
        """分批插入，返回总插入条数。

        ``atomic=True``（默认）时所有批次在同一事务中，任一批失败整体回滚。
        """
        if not records:
            return 0

        tablename = tablename or self._state.selected_table
        if not tablename:
            raise ValueError("未指定表名")

        total = 0

        def _insert_all():
            nonlocal total
            for i in range(0, len(records), size):
                batch = records[i:i + size]
                sql, params = self.query_builder.build_insert(
                    tablename=tablename, data=batch, **kwargs)
                self._executor.execute_sql(
                    sql, params, user_tag=f"批量插入到表{tablename}")
                total += len(batch)
                self.logger.info(
                    f"批量插入到表 {tablename} 成功，本批插入 {len(batch)} 条")

        if atomic:
            with self._conn_manager.transaction():
                _insert_all()
        else:
            _insert_all()

        return total

    def join(self, main_table: str,
             joins: List[Tuple[str, str, JoinType, Dict[str, str]]],
             conditions: Dict = None, fields: Dict[str, List[str]] = None,
             order: Dict[str, bool] = None, limit: int = None, offset: int = None,
             bool_dict: bool = False, **kwargs):
        """执行连接查询并返回结果。"""
        sql, params = self.query_builder.build_join(
            main_table=main_table,
            joins=joins,
            fields=fields,
            conditions=conditions,
            order=order,
            limit=limit,
            offset=offset,
            **kwargs,
        )
        return self._executor.query_sql(sql, params, bool_dict=bool_dict,
                                        user_tag="连接查询")

    # ------------------ SQL 历史记录 ------------------
    def get_all_sql_history(self) -> List[Dict[str, Any]]:
        """获取所有 SQL 历史记录的字典列表；未启用时返回 ``[]``。"""
        if not self._history_manager.enabled:
            return []
        return [record.to_dict() for record in self._history_manager.get_all_records()]

    def get_sql_history_statistics(self) -> Dict[str, Any]:
        """获取 SQL 历史记录统计信息；未启用时返回全零结构。"""
        if not self._history_manager.enabled:
            return {
                'total_records': 0,
                'operation_stats': {},
                'status_stats': {},
                'avg_duration': 0,
                'total_duration': 0,
                'date_range': None,
            }
        return self._history_manager.get_statistics()

    def clear_sql_history(self, keep_recent: int = 0):
        """清空 SQL 历史记录，可保留最近 N 条。"""
        if self._history_manager.enabled:
            self._history_manager.clear_records(keep_recent)
            self.logger.info(f"已清空SQL历史记录，保留最近{keep_recent}条")

    def export_sql_history(self, file_path: str):
        """导出 SQL 历史记录到文件（``.json`` 或 pickle）。"""
        self._history_manager.save_to_file(file_path)
        self.logger.info(f"SQL历史记录已导出到: {file_path}")

    def import_sql_history(self, file_path: str):
        """从文件导入 SQL 历史记录。"""
        self._history_manager.load_from_file(file_path)
        self.logger.info(f"已从文件导入SQL历史记录: {file_path}")

    def enable_sql_history_auto_save(self, save_path: str):
        """启用 SQL 历史记录自动保存。"""
        self._history_manager.enable_auto_save(save_path)
        self.logger.info(f"已启用SQL历史记录自动保存: {save_path}")

    def disable_sql_history_auto_save(self):
        """禁用 SQL 历史记录自动保存。"""
        if self._history_manager.enabled:
            self._history_manager.disable_auto_save()
            self.logger.info("已禁用SQL历史记录自动保存")

    def print_sql_history(self, count: int = 10):
        """打印SQL历史记录摘要"""
        print_history_summary(self._history_manager, count)
