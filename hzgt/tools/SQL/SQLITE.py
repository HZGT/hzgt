# -*- coding: utf-8 -*-
"""SQLite 操作类与 SQL 构建器。

提供建表、字典式增删改查、真实事务、批量写入、CSV 与备份；
无事务时每条语句独立连接，事务/``with`` 上下文复用持久连接。
"""

import re
import sqlite3
from contextlib import contextmanager
from logging import Logger
from typing import Dict, Optional, Any, List, Tuple, Union

from .sqlcore import SQLutilop, QueryBuilder, DBAdapter, JoinType
from .sqlcore.conditions import build_where_clause
from .sqlcore.spec import apply_spec
from .sqlcore.constants import AVAILABLE_OPERATORS_UPPER
from .sqlcore.sqlhistory import print_history_summary
from .sqlcore.sqlite_runtime import (
    SQLiteState,
    SQLiteHistoryManager,
    SQLiteConnectionManager,
    SQLiteExecutor,
    SQLiteMeta,
    SQLiteDataAccess,
    SQLiteMaintenance,
)
from .._dictutil import load_spec, ok, error, count_rows, select_section
from ...core.log import set_log
from ...exceptions import SQLExecutionError


class SQLiteAdapter(DBAdapter):
    """SQLite数据库适配器实现"""

    def __init__(self, db_name: str, logger: Optional[Logger] = None):
        """
        初始化SQLite适配器

        Args:
            db_name: 数据库文件路径
            logger: 日志记录器
        """
        self.db_name = db_name
        self.logger = logger

    def get_connection(self) -> sqlite3.Connection:
        """获取数据库连接"""
        try:
            # 启用外键约束
            conn = sqlite3.connect(self.db_name)
            conn.execute("PRAGMA foreign_keys = ON")

            # 配置连接以返回行为字典
            conn.row_factory = sqlite3.Row

            if self.logger:
                self.logger.debug(f"SQLite数据库连接已建立: {self.db_name}", stacklevel=4)
            return conn
        except sqlite3.Error as e:
            if self.logger:
                self.logger.error(f"SQLite连接失败: {e}")
            raise RuntimeError(f"SQLite数据库连接失败: {e}") from None

    def close_connection(self, connection: sqlite3.Connection):
        """关闭数据库连接"""
        if not connection:
            return
        try:
            connection.close()
        except sqlite3.ProgrammingError:
            # 连接已关闭，重复 close 直接忽略
            pass
        if self.logger:
            self.logger.debug("SQLite数据库连接已关闭")

    def execute_query(self, connection: sqlite3.Connection, sql: str,
                      params: Any = None) -> Tuple[List[Dict[str, Any]], int]:
        """
        执行查询并返回结果

        Args:
            connection: 数据库连接
            sql: SQL语句
            params: 参数

        Returns:
            (结果集, 影响行数)
        """
        cursor = None
        try:
            cursor = connection.cursor()
            cursor.execute(sql, params or ())

            # 获取结果
            if cursor.description:  # SELECT查询有结果
                # 将结果转换为字典列表
                columns = [col[0] for col in cursor.description]
                results = []
                for row in cursor.fetchall():
                    results.append({columns[i]: row[i] for i in range(len(columns))})
                return results, cursor.rowcount
            else:
                # 非SELECT查询，无结果集
                return [], cursor.rowcount
        except sqlite3.Error as e:
            if self.logger:
                self.logger.error(f"执行SQL失败: {sql} | 参数: {params} | 错误: {e}")
            raise SQLExecutionError(e) from e
        finally:
            if cursor:
                cursor.close()

    def get_last_insert_id(self, connection: sqlite3.Connection, table_name: str = None) -> int:
        """获取最后插入的ID"""
        cursor = None
        try:
            cursor = connection.cursor()
            cursor.execute("SELECT last_insert_rowid()")
            result = cursor.fetchone()
            return result[0] if result else None
        finally:
            if cursor:
                cursor.close()

    def get_placeholder_style(self) -> str:
        """获取参数占位符样式"""
        return "?"

    @staticmethod
    def format_table_creation(tablename: str,
                              columns: Dict[str, Dict[str, str]],
                              primary_keys: List[str],
                              **kwargs) -> tuple[str, list[str]]:
        """
        格式化建表语句

        Args:
            tablename: 表名
            columns: 列定义 {列名: {type: 类型, constraint: 约束}}
            primary_keys: 主键列表
            **kwargs: 额外参数

        Returns:
            建表SQL
        """
        column_defs = []
        for column, details in columns.items():
            if isinstance(details, str):
                # 简单类型定义
                column_defs.append(f'"{column}" {details}')
            else:
                # 详细定义
                type_def = details.get("type", "TEXT")
                constraint = details.get("constraint", "")
                column_defs.append(f'"{column}" {type_def} {constraint}'.strip())

        # 添加主键定义
        if primary_keys:
            pk_cols = ", ".join([f'"{pk}"' for pk in primary_keys])
            column_defs.append(f"PRIMARY KEY ({pk_cols})")

        # 添加索引定义
        indices = kwargs.get("indices", [])
        foreign_keys = kwargs.get("foreign_keys", {})

        # 添加外键约束
        for fk_col, fk_def in foreign_keys.items():
            ref_table = fk_def.get("table")
            ref_col = fk_def.get("column", "id")
            on_delete = fk_def.get("on_delete", "CASCADE")
            on_update = fk_def.get("on_update", "CASCADE")
            column_defs.append(
                f'FOREIGN KEY ("{fk_col}") REFERENCES "{ref_table}"("{ref_col}") '
                f'ON DELETE {on_delete} ON UPDATE {on_update}'
            )

        # WITHOUT ROWID优化
        without_rowid = kwargs.get("without_rowid", False)
        without_rowid_clause = "WITHOUT ROWID" if without_rowid else ""

        sql = (f'CREATE TABLE {"IF NOT EXISTS " if kwargs.get("if_not_exists", True) else ""}"{tablename}" (\n'
               f'  {",  ".join(column_defs)}\n'
               f') {without_rowid_clause}')

        # 构建索引创建语句（SQLite中通常作为单独的语句）
        index_statements = []
        for idx in indices:
            if isinstance(idx, dict):
                idx_name = idx.get("name", f"idx_{tablename}_{'_'.join(idx.get('columns', []))}")
                idx_type = "UNIQUE INDEX" if idx.get("unique", False) else "INDEX"
                idx_cols = idx.get("columns", [])
                if idx_cols:
                    idx_cols_str = ", ".join([f'"{col}"' for col in idx_cols])
                    index_sql = f'CREATE {idx_type} IF NOT EXISTS "{idx_name}" ON "{tablename}"({idx_cols_str})'
                    index_statements.append(index_sql)

        return sql, index_statements


class SQLiteQueryBuilder(QueryBuilder):
    """SQLite查询构建器实现"""

    def __init__(self, logger: Optional[Logger] = None):
        """
        初始化SQLite查询构建器

        Args:
            logger: 日志记录器
        """
        self.logger = logger

    @staticmethod
    def escape_identifier(identifier: str) -> str:
        """转义标识符(表名、列名)"""
        return '"' + identifier.replace('"', '""') + '"'

    def _build_where_clause(self, conditions: Optional[Dict]) -> Tuple[str, List]:
        """构建 WHERE 子句和参数（复用 sqlcore.conditions 的共享实现）。"""
        return build_where_clause(conditions, self.escape_identifier, "?")

    def build_select(self,
                     tablename: str,
                     fields: Optional[List[str]] = None,
                     conditions: Optional[Dict] = None,
                     order: Optional[Dict[str, bool]] = None,
                     limit: Optional[int] = None,
                     offset: Optional[int] = None,
                     group_by: Optional[List[str]] = None,
                     having: Optional[Dict] = None,
                     **kwargs) -> Tuple[str, List]:
        """构建SELECT语句"""
        # 处理表名和字段
        safe_table = self.escape_identifier(tablename)
        fields_str = "*"
        if fields:
            safe_fields = [self.escape_identifier(f) for f in fields]
            fields_str = ", ".join(safe_fields)

        # 基础查询
        sql = f"SELECT {fields_str} FROM {safe_table}"
        params = []

        # 处理WHERE条件
        where_clause, where_params = self._build_where_clause(conditions)
        if where_clause:
            sql += f" WHERE {where_clause}"
            params.extend(where_params)

        # 处理GROUP BY
        if group_by:
            group_by_fields = [self.escape_identifier(g) for g in group_by]
            sql += f" GROUP BY {', '.join(group_by_fields)}"

            # 处理HAVING
            if having:
                having_clause, having_params = self._build_where_clause(having)
                if having_clause:
                    sql += f" HAVING {having_clause}"
                    params.extend(having_params)

        # 处理排序
        if order:
            order_parts = []
            for col, asc in order.items():
                direction = "ASC" if asc else "DESC"
                order_parts.append(f"{self.escape_identifier(col)} {direction}")
            if order_parts:
                sql += f" ORDER BY {', '.join(order_parts)}"

        # 处理分页
        if limit is not None:
            sql += f" LIMIT ?"
            params.append(int(limit))
            if offset is not None:
                sql += f" OFFSET ?"
                params.append(int(offset))

        return sql, params

    def build_insert(self,
                     tablename: str,
                     data: Union[Dict[str, Any], List[Dict[str, Any]]],
                     **kwargs) -> Tuple[str, List]:
        """构建INSERT语句"""
        safe_table = self.escape_identifier(tablename)

        # 处理单行或多行插入
        is_batch = isinstance(data, list)
        records = data if is_batch else [data]
        if not records:
            raise ValueError("没有数据可插入")

        # 获取所有字段名
        fields = list(records[0].keys())
        safe_fields = [self.escape_identifier(field) for field in fields]
        fields_str = ", ".join(safe_fields)

        # 构建占位符
        values_placeholder = "(" + ", ".join(["?"] * len(fields)) + ")"

        # 构建批量插入的值
        values = []
        for record in records:
            record_values = [record.get(field) for field in fields]
            values.extend(record_values)

        # 处理插入选项
        ignore = kwargs.get("ignore", False)
        conflict_action = kwargs.get("conflict_action", "ABORT")
        conflict_columns = kwargs.get("conflict_columns", [])

        # 构建SQL (SQLite 使用 INSERT OR 语法)
        if ignore:
            conflict_action = "IGNORE"

        sql = f"INSERT OR {conflict_action} INTO {safe_table} ({fields_str}) VALUES "

        # SQLite 单条语句只支持一组占位符，批量由上层 executemany 处理
        sql += values_placeholder

        # SQLite ON CONFLICT 子句 (类似于MySQL的ON DUPLICATE KEY UPDATE)
        if conflict_columns and kwargs.get("update_on_conflict") and not ignore:
            update_values = kwargs.get("update_values", {})
            if update_values:
                conflict_fields = ", ".join([self.escape_identifier(col) for col in conflict_columns])
                update_parts = []
                for field, value in update_values.items():
                    update_parts.append(f"{self.escape_identifier(field)} = ?")
                    values.append(value)
                sql += f" ON CONFLICT({conflict_fields}) DO UPDATE SET {', '.join(update_parts)}"

        return sql, values

    def build_update(self,
                     tablename: str,
                     update_values: Dict[str, Any],
                     conditions: Optional[Dict] = None,
                     **kwargs) -> Tuple[str, List]:
        """构建UPDATE语句"""
        if not update_values:
            raise ValueError("没有要更新的数据")

        safe_table = self.escape_identifier(tablename)

        # 构建SET子句
        set_parts = []
        set_params = []
        for field, value in update_values.items():
            safe_field = self.escape_identifier(field)
            set_parts.append(f"{safe_field} = ?")
            set_params.append(value)

        # 构建WHERE子句
        where_clause, where_params = self._build_where_clause(conditions)

        # 构建SQL
        sql = f"UPDATE {safe_table} SET {', '.join(set_parts)}"
        params = set_params

        if where_clause:
            sql += f" WHERE {where_clause}"
            params.extend(where_params)

        return sql, params

    def build_delete(self,
                     tablename: str,
                     conditions: Optional[Dict] = None,
                     **kwargs) -> Tuple[str, List]:
        """构建DELETE语句"""
        safe_table = self.escape_identifier(tablename)

        # 构建WHERE子句
        where_clause, where_params = self._build_where_clause(conditions)

        # 构建SQL
        sql = f"DELETE FROM {safe_table}"
        params = []

        if where_clause:
            sql += f" WHERE {where_clause}"
            params.extend(where_params)

        return sql, params

    def build_create_table(self,
                           tablename: str,
                           schema: Dict[str, Any],
                           primary_key: Optional[List[str]] = None,
                           if_not_exists: bool = True,
                           **kwargs) -> tuple[str, list[str]]:
        """构建CREATE TABLE语句"""
        # 验证表名
        if not re.match(r'^[a-zA-Z0-9_]+$', tablename):
            raise ValueError("表名只能包含字母、数字和下划线")

        safe_table = self.escape_identifier(tablename)

        # 处理列定义
        column_defs = []
        for column, details in schema.items():
            col_def = None

            if isinstance(details, str):
                # 简单格式: {column: "INTEGER PRIMARY KEY"}
                col_def = f"{self.escape_identifier(column)} {details}"
            elif isinstance(details, dict):
                # 详细格式: {column: {type: "INTEGER", constraint: "PRIMARY KEY"}}
                col_type = details.get("type", "TEXT")
                constraint = details.get("constraint", "")
                col_def = f"{self.escape_identifier(column)} {col_type} {constraint}".strip()

            if col_def:
                column_defs.append(col_def)

        # 处理主键
        if primary_key:
            # 检查是否已经在列定义中指定了主键
            has_primary_key = any("PRIMARY KEY" in str(details).upper() for details in schema.values())
            if not has_primary_key:
                safe_pk = [self.escape_identifier(pk) for pk in primary_key]
                column_defs.append(f"PRIMARY KEY ({', '.join(safe_pk)})")

        # 处理外键
        foreign_keys = kwargs.get("foreign_keys", {})
        for fk_col, fk_def in foreign_keys.items():
            ref_table = fk_def.get("table")
            ref_col = fk_def.get("column", "id")
            on_delete = fk_def.get("on_delete", "CASCADE")
            on_update = fk_def.get("on_update", "CASCADE")
            column_defs.append(
                f'FOREIGN KEY ({self.escape_identifier(fk_col)}) '
                f'REFERENCES {self.escape_identifier(ref_table)}({self.escape_identifier(ref_col)}) '
                f'ON DELETE {on_delete} ON UPDATE {on_update}'
            )

        # 处理索引
        indices = []
        for idx in kwargs.get("indices", []):
            if isinstance(idx, dict):
                idx_name = idx.get("name", f"idx_{tablename}_{'_'.join(idx.get('columns', []))}")
                idx_type = "UNIQUE" if idx.get("unique", False) else ""
                idx_cols = [self.escape_identifier(col) for col in idx.get("columns", [])]
                if idx_cols:
                    indices.append((idx_name, idx_type, idx_cols))

        # 其他选项
        without_rowid = "WITHOUT ROWID" if kwargs.get("without_rowid", False) else ""

        # 构建最终SQL
        sql = (f"CREATE TABLE {f'IF NOT EXISTS ' if if_not_exists else ''}{safe_table} (\n"
               f"  {',  '.join(column_defs)}\n"
               f") {without_rowid}")

        # SQLite不在CREATE TABLE中创建索引，需要额外的语句
        index_sqls = []
        for idx_name, idx_type, idx_cols in indices:
            index_sqls.append(
                f"CREATE {idx_type} INDEX IF NOT EXISTS {self.escape_identifier(idx_name)} "
                f"ON {safe_table}({', '.join(idx_cols)})"
            )

        return sql, index_sqls

    def build_drop_table(self,
                         tablename: str,
                         if_exists: bool = True) -> str:
        """构建DROP TABLE语句"""
        safe_table = self.escape_identifier(tablename)
        return f"DROP TABLE {f'IF EXISTS ' if if_exists else ''}{safe_table}"

    def build_join(self,
                   main_table: str,
                   joins: List[Tuple[str, str, JoinType, Dict[str, str]]],
                   fields: Optional[Dict[str, List[str]]] = None,
                   conditions: Optional[Dict] = None,
                   order: Optional[Dict[str, bool]] = None,
                   limit: Optional[int] = None,
                   offset: Optional[int] = None,
                   **kwargs) -> Tuple[str, List]:
        """构建连接查询语句"""
        # 处理主表
        safe_main_table = self.escape_identifier(main_table)
        main_alias = kwargs.get("main_alias", "t0")
        from_clause = f"{safe_main_table} AS {main_alias}"

        # 处理连接
        join_clauses = []
        join_params = []
        for i, (table, alias, join_type, join_conds) in enumerate(joins, 1):
            safe_table = self.escape_identifier(table)
            join_conditions = []

            # 构建连接条件
            for main_col, join_col in join_conds.items():
                main_table_prefix = kwargs.get("main_alias", "t0")
                join_conditions.append(
                    f"{main_table_prefix}.{self.escape_identifier(main_col)} = {alias}.{self.escape_identifier(join_col)}"
                )

            join_clause = f"{join_type.value} {safe_table} AS {alias} ON {' AND '.join(join_conditions)}"
            join_clauses.append(join_clause)

        # 处理字段选择
        select_fields = []
        if fields:
            for table_alias, cols in fields.items():
                for col in cols:
                    select_fields.append(f"{table_alias}.{self.escape_identifier(col)} AS {table_alias}_{col}")
        else:
            # 默认选择所有字段
            select_fields.append(f"{main_alias}.*")
            for _, alias, _, _ in joins:
                select_fields.append(f"{alias}.*")

        # 构建基础查询
        sql = f"SELECT {', '.join(select_fields)} FROM {from_clause} {' '.join(join_clauses)}"
        params = join_params.copy()

        # 处理WHERE条件
        if conditions:
            # 需要特殊处理条件，因为它们可能引用表别名
            where_clause, where_params = self._build_where_clause(conditions)
            if where_clause:
                sql += f" WHERE {where_clause}"
                params.extend(where_params)

        # 处理排序
        if order:
            order_parts = []
            for col, asc in order.items():
                direction = "ASC" if asc else "DESC"
                # 检查是否包含表别名
                if "." in col:
                    order_parts.append(f"{col} {direction}")
                else:
                    # 假设是主表字段
                    order_parts.append(f"{main_alias}.{self.escape_identifier(col)} {direction}")

            if order_parts:
                sql += f" ORDER BY {', '.join(order_parts)}"

        # 处理分页
        if limit is not None:
            sql += f" LIMIT ?"
            params.append(int(limit))
            if offset is not None:
                sql += f" OFFSET ?"
                params.append(int(offset))

        return sql, params


class SQLiteop(SQLutilop):
    """SQLite 操作工具，基于抽象框架实现。

    这是唯一对外入口：内部按职责拆成连接 / 事务、语句执行、元数据与
    库表、数据操作、维护与历史记录等多个协作者（见
    :mod:`hzgt.tools.SQL.sqlcore.sqlite_runtime`），``SQLiteop`` 只做组合与委托，
    构造参数和全部公开方法签名保持不变。

    既可以直接调用 ``select/insert/update/delete`` 等方法，也可以用
    :meth:`apply` 以字典 / JSON 描述一次操作。

    Args:
        db_name: SQLite 数据库文件路径。
        logger: 日志记录器；省略时创建 ``logs/sqlite`` 默认记录器。
    """

    def __init__(self, db_name: str, logger: Optional[Logger] = None):
        """
        初始化SQLite操作工具

        Args:
            db_name: 数据库文件路径
            logger: 日志记录器
        """
        # 日志配置
        super().__init__(logger)

        self.db_name = db_name
        self.adapter = SQLiteAdapter(db_name, self.logger)
        self.query_builder = SQLiteQueryBuilder(self.logger)

        # 运行状态由协作类共享；对外仍通过 select_table/get_curtable 使用
        self._state = SQLiteState(db_name)

        # SQL 历史记录：构造签名保持不变，默认开启，可通过 enable_history 关闭
        self.enable_history = True
        self._history_manager = SQLiteHistoryManager(
            state=self._state,
            enabled=lambda: self.enable_history,
            logger=self.logger,
        )

        # 连接、持久连接与嵌套事务
        self._conn_manager = SQLiteConnectionManager(
            adapter=self.adapter,
            logger=self.logger,
            state=self._state,
            history=self._history_manager,
        )

        # 底层语句执行（自动提交、历史记录）
        self._executor = SQLiteExecutor(
            adapter=self.adapter,
            logger=self.logger,
            state=self._state,
            history=self._history_manager,
            connection=self._conn_manager,
        )

        # 元数据与库/表管理
        self._meta = SQLiteMeta(
            builder=self.query_builder,
            logger=self.logger,
            state=self._state,
            executor=self._executor,
        )

        # 业务数据操作（增删改查、分页、upsert、批量插入）
        self._data = SQLiteDataAccess(
            builder=self.query_builder,
            logger=self.logger,
            state=self._state,
            executor=self._executor,
            connection=self._conn_manager,
            meta=self._meta,
        )

        # 维护能力（WAL、CSV、脚本、备份）
        self._maintenance = SQLiteMaintenance(
            adapter=self.adapter,
            logger=self.logger,
            state=self._state,
            executor=self._executor,
            data=self._data,
            meta=self._meta,
        )

        self.logger.info(f'SQLite工具初始化完成，数据库: {db_name}')

    def _create_default_logger(self) -> Logger:
        """
        创建默认日志记录器

        Returns:
            Logger: 日志记录器实例
        """
        return set_log("hzgt.sqlite", fpath="logs", fname="sqlite")

    # ------------------ 连接与事务 ------------------
    def connect(self) -> sqlite3.Connection:
        """建立（或复用）持久连接，供事务与 ``with`` 上下文使用。"""
        return self._conn_manager.connect()

    def close(self) -> None:
        """关闭持久连接；存在未提交事务时先回滚。"""
        self._conn_manager.close()

    def commit(self) -> None:
        """提交持久连接上的事务。"""
        self._conn_manager.commit()

    def rollback(self) -> None:
        """回滚持久连接上的事务。"""
        self._conn_manager.rollback()

    def _begin_transaction(self) -> None:
        """开始事务（委托 :class:`SQLiteConnectionManager`，支持嵌套计数）。"""
        self._conn_manager.begin_transaction()

    def _end_transaction(self, commit: bool = True) -> None:
        """结束事务（委托 :class:`SQLiteConnectionManager`）。"""
        self._conn_manager.end_transaction(commit)

    @contextmanager
    def transaction(self):
        """事务上下文管理器。

        委托 :meth:`SQLiteConnectionManager.transaction`；异常时回滚并包装为
        :data:`~hzgt.exceptions.SQLExecutionError`。``with db.transaction():``
        用法不变，嵌套时只有最外层提交 / 回滚。
        """
        with self._conn_manager.transaction():
            yield

    def _acquire_connection(self) -> Tuple[sqlite3.Connection, bool]:
        """返回 ``(连接, 是否由本次调用负责关闭)``；事务中复用持久连接。"""
        return self._conn_manager.acquire()

    def _release_connection(self, connection: sqlite3.Connection, owned: bool) -> None:
        """释放 :meth:`_acquire_connection` 返回的连接。"""
        self._conn_manager.release(connection, owned)

    # ------------------ 字典 / JSON 式入口 ------------------
    @classmethod
    def from_dict(cls, cfg: Union[Dict[str, Any], str]) -> "SQLiteop":
        """根据字典或 JSON 字符串创建实例。

        用法::

            db = SQLiteop.from_dict({"db_name": "demo.db"})
            db.apply({"action": "create_table", "table": "user",
                      "columns": {"id": "INTEGER PRIMARY KEY", "name": "TEXT"}})
            db.apply({"action": "insert", "table": "user", "record": {"id": 1, "name": "a"}})

        配置中也允许嵌套在 ``{"sqlite": {...}}`` 下。
        """
        data = load_spec(cfg)
        data = select_section(data, "sqlite")
        db_name = (data.get("db_name") or data.get("database")
                   or data.get("path") or data.get("db"))
        if not db_name:
            raise ValueError("SQLite 配置缺少 db_name/database/path")
        return cls(str(db_name), logger=data.get("logger"))

    @classmethod
    def from_json(cls, text: str) -> "SQLiteop":
        """同 :meth:`from_dict`，显式声明入参为 JSON 字符串。"""
        return cls.from_dict(text)

    @classmethod
    def open(cls, cfg: Union[Dict[str, Any], str]) -> "SQLiteop":
        """构造实例（SQLite 按语句建立连接，无额外连接步骤）。"""
        return cls.from_dict(cfg)

    def apply(self, spec: Union[Dict[str, Any], str], raise_on_error: bool = False) -> Dict[str, Any]:
        """用一条字典 / JSON 完成一次数据库操作，返回统一结构。"""
        return apply_spec(self, spec, raise_on_error, dialect="sqlite")

    def execute(self, sql: str, args: Optional[Union[tuple, dict, list]] = None) -> Any:
        """
        执行SQL语句

        Args:
            sql: SQL语句
            args: 参数

        Returns:
            - 读取型语句（SELECT/PRAGMA/WITH/EXPLAIN/DESCRIBE）：结果列表（无结果时为 ``[]``）
            - 写入/DDL 语句：影响行数（int）

        Raises:
            SQLExecutionError: 执行失败
        """
        return self._executor.execute(sql, args)

    def executemany(self, sql: str, args_list: List[Union[tuple, dict]]) -> Any:
        """批量执行SQL语句，返回影响行数；空列表返回 ``None``。"""
        return self._executor.executemany(sql, args_list)

    def _query_sql(self, sql: str, args: Optional[Union[tuple, dict, list]] = None,
                bool_dict: bool = False) -> Union[List[Dict[str, Any]], Dict[str, Any]]:
        """
        执行查询并返回结果集

        Args:
            sql: SQL查询语句
            args: 查询参数
            bool_dict: 返回格式为 True 字典Dict[str, Any] False 列表List[Dict[str, Any]]

        Returns:
            查询结果列表，每项为一个字典
        """
        return self._executor.query_sql(sql, args, bool_dict=bool_dict)

    def _query_one(self, sql: str, args: Optional[Union[tuple, dict, list]] = None) -> Optional[Dict[str, Any]]:
        """
        查询单条记录

        Args:
            sql: SQL查询语句
            args: 查询参数

        Returns:
            单条记录字典，未找到时返回None
        """
        return self._executor.query_one(sql, args)

    # ------------------ 元数据与库表 ------------------
    def get_tables(self) -> list[str]:
        """返回库中所有表名；空库返回 ``[]``。"""
        return self._meta.get_tables()

    def select_table(self, table_name: str):
        """
        选择表

        Args:
            table_name: 表名
        """
        self._meta.select_table(table_name)

    def get_curdb(self) -> str:
        """返回当前数据库文件路径（与 Mysqlop.get_curdb 对齐）。"""
        return self._meta.get_curdb()

    def get_curtable(self) -> str:
        """返回当前表名；未选择时抛 ``RuntimeError``。"""
        return self._meta.get_curtable()

    def table_exists(self, table_name: str) -> bool:
        """
        检查表是否存在

        Args:
            table_name: 表名

        Returns:
            表是否存在
        """
        return self._meta.table_exists(table_name)

    def get_columns(self, table_name: str) -> List[str]:
        """
        获取表的列名列表

        Args:
            table_name: 表名

        Returns:
            列名列表
        """
        return self._meta.get_columns(table_name)

    def column_exists(self, table_name: str, column_name: str) -> bool:
        """
        检查表中是否存在某列

        Args:
            table_name: 表名
            column_name: 列名

        Returns:
            列是否存在
        """
        return self._meta.column_exists(table_name, column_name)

    def create_table(self, table_name: str, columns: Dict[str, str], primary_key: List[str] = None,
                     if_not_exists: bool = True, **kwargs):
        """
        创建表

        Args:
            table_name: 表名
            columns: 列定义 {列名: 类型}
            primary_key: 主键列表
            if_not_exists: 是否添加IF NOT EXISTS子句
            **kwargs: 其他参数（外键、索引、WITHOUT ROWID 等）
        """
        return self._meta.create_table(table_name, columns, primary_key,
                                       if_not_exists, **kwargs)

    def drop_table(self, table_name: str = '', if_exists: bool = True):
        """
        删除表

        Args:
            table_name: 表名
            if_exists: 是否添加IF EXISTS子句
        """
        return self._meta.drop_table(table_name, if_exists)

    # ------------------ 数据操作 ------------------
    def insert(self, table_name: str = '', record: Union[Dict[str, Any], List[Dict[str, Any]]] = None,
               return_id: bool = False, **kwargs):
        """
        插入数据

        Args:
            table_name: 表名
            record: 记录或记录列表
            return_id: 是否返回插入ID（单条插入有效）
            **kwargs: 其他参数（``ignore`` / ``ignore_duplicates`` 等）

        Returns:
            如果return_id为True，返回插入ID
        """
        return self._data.insert(table_name, record, return_id=return_id, **kwargs)

    def select(self, table_name: str = "", conditions: Dict = None,
               order: Dict[str, bool] = None, fields: List[str] = None,
               limit: int = None, offset: int = None, bool_dict: bool = False, **kwargs):
        """
        查询数据

        Args:
            table_name: 表名
            conditions: 查询条件
            order: 排序条件
            fields: 查询字段
            limit: 限制记录数
            offset: 跳过记录数
            bool_dict: 返回格式为 True 字典Dict[str, Any] False 列表List[Dict[str, Any]]
            **kwargs: 其他参数（如 ``group_by`` / ``having``）

        Returns:
            查询结果列表
        """
        return self._data.select(table_name, conditions, order, fields,
                                 limit, offset, bool_dict, **kwargs)

    def update(self, table_name: str = '', update_values: Dict[str, Any] = None,
               conditions: Dict = None, **kwargs):
        """
        更新数据

        Args:
            table_name: 表名
            update_values: 更新值
            conditions: 更新条件
            **kwargs: 其他参数

        Returns:
            更新的行数
        """
        return self._data.update(table_name, update_values, conditions, **kwargs)

    def delete(self, table_name: str = '', conditions: Dict = None, **kwargs):
        """
        删除数据

        Args:
            table_name: 表名
            conditions: 删除条件
            **kwargs: 其他参数

        Returns:
            删除的行数
        """
        return self._data.delete(table_name, conditions, **kwargs)

    def join(self, main_table: str, joins: List[Tuple[str, str, JoinType, Dict[str, str]]],
             conditions: Dict = None, fields: Dict[str, List[str]] = None,
             order: Dict[str, bool] = None, limit: int = None, offset: int = None,
             bool_dict: bool = False, **kwargs):
        """
        执行连接查询

        Args:
            main_table: 主表
            joins: 连接定义
            conditions: 查询条件
            fields: 查询字段
            order: 排序条件
            limit: 限制记录数
            offset: 跳过记录数
            bool_dict: 返回格式为 True 字典Dict[str, Any] False 列表List[Dict[str, Any]]
            **kwargs: 其他参数

        Returns:
            查询结果
        """
        return self._data.join(main_table, joins, conditions, fields,
                               order, limit, offset, bool_dict, **kwargs)

    def batch_insert(self, table_name: str, records: List[Dict[str, Any]],
                     batch_size: int = 1000, **kwargs):
        """
        批量插入数据

        Args:
            table_name: 表名
            records: 记录列表
            batch_size: 每批大小
            **kwargs: 其他参数；``atomic=True`` 时整批放在同一事务中

        Returns:
            插入的记录数
        """
        return self._data.batch_insert(table_name, records, batch_size, **kwargs)

    def upsert(self, table_name: str, record: Dict[str, Any],
               unique_fields: List[str], **kwargs) -> bool:
        """存在则更新、不存在则插入（SQLite 原生 ``ON CONFLICT``）。

        Args:
            table_name: 表名；省略时使用当前表。
            record: 记录字典。
            unique_fields: 冲突判定字段（主键或唯一索引列）。
            **kwargs: 其他建 SQL 选项。

        Returns:
            恒为 ``True``。
        """
        return self._data.upsert(table_name, record, unique_fields, **kwargs)

    def paginate(self, table_name: str = "", conditions: Dict = None,
                 fields: List[str] = None, order: Dict[str, bool] = None,
                 page: int = 1, page_size: int = 100) -> Tuple[List[Dict[str, Any]], int]:
        """分页查询，返回 ``(当前页数据, 总记录数)``。"""
        return self._data.paginate(table_name, conditions, fields, order,
                                   page, page_size)

    def _escape_identifier(self, identifier: str) -> str:
        """
        转义标识符

        Args:
            identifier: 标识符

        Returns:
            转义后的标识符
        """
        return self._meta.escape_identifier(identifier)

    # ------------------ 维护能力 ------------------
    def enable_wal(self) -> None:
        """
        启用 WAL 模式（Write-Ahead Logging）, 提高并发性能.
        """
        self._maintenance.enable_wal()

    def migrate_db(self, table_name: str, new_columns: Dict[str, str]) -> None:
        """
        数据库迁移: 添加新列.

        Args:
            table_name: 表名
            new_columns: 新列名和类型的字典
        """
        self._meta.migrate_db(table_name, new_columns)

    def export_to_csv(self, table_name: str, csv_path: str) -> None:
        """
        将表数据导出到 CSV 文件.

        Args:
            table_name: 表名
            csv_path: CSV 文件路径
        """
        self._maintenance.export_to_csv(table_name, csv_path)

    def import_from_csv(self, table_name: str, csv_path: str) -> None:
        """
        从 CSV 文件导入数据到表.

        Args:
            table_name: 表名
            csv_path: CSV 文件路径
        """
        self._maintenance.import_from_csv(table_name, csv_path)

    def execute_sql_script(self, script_path: str) -> None:
        """
        执行 SQL 脚本文件.

        Args:
            script_path: SQL 脚本文件路径
        """
        self._maintenance.execute_sql_script(script_path)

    def backup_db(self, target_db: str) -> None:
        """
        备份数据库.

        Args:
            target_db: 目标数据库文件名
        """
        self._maintenance.backup_db(target_db)

    # ------------------ SQL 历史记录 ------------------
    def get_all_sql_history(self) -> List[Dict[str, Any]]:
        """获取所有SQL历史记录的字典列表；未启用时返回 ``[]``。"""
        if not self._history_manager.enabled:
            return []
        return [record.to_dict() for record in self._history_manager.get_all_records()]

    def get_sql_history_statistics(self) -> Dict[str, Any]:
        """获取SQL历史记录统计信息；未启用时返回全零结构。"""
        if not self._history_manager.enabled:
            return {
                'total_records': 0,
                'operation_stats': {},
                'status_stats': {},
                'avg_duration': 0,
                'total_duration': 0,
                'date_range': None
            }
        return self._history_manager.get_statistics()

    def clear_sql_history(self, keep_recent: int = 0):
        """
        清空SQL历史记录

        Args:
            keep_recent: 保留最近N条记录
        """
        if self._history_manager.enabled:
            self._history_manager.clear_records(keep_recent)
            self.logger.info(f"已清空SQL历史记录，保留最近{keep_recent}条")

    def export_sql_history(self, file_path: str):
        """
        导出SQL历史记录到文件

        Args:
            file_path: 导出文件路径
        """
        self._history_manager.save_to_file(file_path)
        self.logger.info(f"SQL历史记录已导出到: {file_path}")

    def import_sql_history(self, file_path: str):
        """
        从文件导入SQL历史记录

        Args:
            file_path: 导入文件路径
        """
        self._history_manager.load_from_file(file_path)
        self.logger.info(f"已从文件导入SQL历史记录: {file_path}")

    def enable_sql_history_auto_save(self, save_path: str):
        """
        启用SQL历史记录自动保存

        Args:
            save_path: 保存文件路径
        """
        self._history_manager.enable_auto_save(save_path)
        self.logger.info(f"已启用SQL历史记录自动保存: {save_path}")

    def disable_sql_history_auto_save(self):
        """禁用SQL历史记录自动保存"""
        if self._history_manager.enabled:
            self._history_manager.disable_auto_save()
            self.logger.info("已禁用SQL历史记录自动保存")

    def print_sql_history(self, count: int = 10):
        """打印SQL历史记录摘要"""
        print_history_summary(self._history_manager, count)
