# -*- coding: utf-8 -*-
"""MySQL 操作类与 SQL 构建器。

``Mysqlop`` 提供字典式增删改查、事务、分页/分片、库表管理、
诊断与 SQL 历史记录能力。
"""

from __future__ import annotations

import queue
import re
import threading
import time
from contextlib import contextmanager
from logging import Logger
from typing import Dict, Optional, Any, List, Tuple, Union, Generator, Callable

from ._core.common import load_spec, select_section
from ._core import SQLExecutionStatus, JoinType
from ._core import SQLutilop, ConnectionPool, QueryBuilder, DBAdapter
from ._core.conditions import build_operator_clause, build_where_clause
from ._core.constants import (
    AGGREGATE_FUNCTIONS,
    SQL_FUNCTIONS,
)
from ._core.mysql_runtime import (
    MySQLState,
    MySQLHistoryManager,
    MySQLConnectionManager,
    MySQLExecutor,
    MySQLMeta,
    MySQLDataAccess,
)
from ._core.spec import apply_spec
from ._core.sqlhistory import SQLHistoryRecord, print_history_summary
from ..core.log import set_log

__all__ = [
    "Mysqlop", "MySQLAdapter", "MySQLQueryBuilder", "MySQLConnectionPool",
]


def __getattr__(name):
    """按名称提供 ``pymysql`` 符号（首次访问时导入并缓存）。

    支持 ``pymysql`` / ``Connection`` / ``DictCursor`` / ``SSCursor``。
    """
    if name == "pymysql":
        import pymysql
        globals()[name] = pymysql
        return pymysql
    if name == "Connection":
        from pymysql.connections import Connection
        globals()[name] = Connection
        return Connection
    if name in ("DictCursor", "SSCursor"):
        import pymysql.cursors
        value = getattr(pymysql.cursors, name)
        globals()[name] = value
        return value
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def _ensure_driver():
    """真正使用 MySQL 时再把 pymysql 符号放入模块全局。

    PEP 562 的模块 ``__getattr__`` 只对 ``MYSQL.xxx`` 属性访问生效，
    函数体里的裸名字不会触发它；这里显式加载并缓存，保证构造/建池可用。
    """
    global pymysql, Connection, DictCursor, SSCursor
    pymysql = __getattr__("pymysql")
    Connection = __getattr__("Connection")
    DictCursor = __getattr__("DictCursor")
    SSCursor = __getattr__("SSCursor")


class MySQLAdapter(DBAdapter):
    """MySQL数据库适配器实现"""

    def __init__(self, host: str, port: int, user: str, passwd: str,
                 database: str = None, charset: str = "utf8", logger: Logger = None):
        """
        初始化MySQL适配器

        Args:
            host: MySQL数据库地址
            port: 端口
            user: 用户名
            passwd: 密码
            database: 数据库名
            charset: 字符集
            logger: 日志记录器
        """
        _ensure_driver()
        self.config = {
            "host": str(host),
            "port": int(port),
            "user": str(user),
            "password": str(passwd),
            "database": database,
            "charset": charset,
            "autocommit": False,
            "cursorclass": DictCursor  # 使用字典游标
        }
        self.logger = logger

    def get_connection(self) -> Connection:
        """获取数据库连接"""
        try:
            conn = pymysql.connect(**self.config)
            if self.logger:
                self.logger.debug("MySQL数据库连接已建立")
            return conn
        except pymysql.Error as e:
            if self.logger:
                self.logger.error(f"MySQL连接失败: {e}")
            raise RuntimeError(f"MySQL数据库连接失败: {e}") from e

    def close_connection(self, connection: Connection):
        """关闭数据库连接"""
        if connection and connection.open:
            connection.close()
            if self.logger:
                self.logger.debug("MySQL数据库连接已关闭")

    def execute_query(self, connection: Connection, sql: str,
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
            affected_rows = cursor.execute(sql, params)
            results = cursor.fetchall() if cursor.description else []
            return results, affected_rows
        except pymysql.Error as e:
            if self.logger:
                self.logger.error(f"执行SQL失败: {sql} | 参数: {params} | 错误: {e}")
            raise RuntimeError(f"执行SQL失败: {sql} | 错误: {e}") from e
        finally:
            if cursor:
                cursor.close()

    def get_last_insert_id(self, connection: Connection, tablename: str = None) -> Optional[tuple[Any, ...]]:
        """获取最后插入的ID"""
        cursor = None
        try:
            cursor = connection.cursor()
            cursor.execute("SELECT LAST_INSERT_ID()")
            result = cursor.fetchone()
            return result
        finally:
            if cursor:
                cursor.close()

    def get_placeholder_style(self) -> str:
        """获取参数占位符样式"""
        return "%s"

    @staticmethod
    def format_table_creation(tablename: str,
                              columns: Dict[str, Dict[str, str]],
                              primary_keys: List[str],
                              **kwargs) -> str:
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
                column_defs.append(f"`{column}` {details}")
            else:
                # 详细定义
                type_def = details.get("type", "VARCHAR(255)")
                constraint = details.get("constraint", "")
                column_defs.append(f"`{column}` {type_def} {constraint}".strip())

        # 添加主键定义
        if primary_keys:
            pk_cols = ", ".join([f"`{pk}`" for pk in primary_keys])
            column_defs.append(f"PRIMARY KEY ({pk_cols})")

        # 添加索引定义
        indices = kwargs.get("indices", [])
        for idx in indices:
            if isinstance(idx, dict):
                idx_name = idx.get("name", "")
                idx_type = idx.get("type", "INDEX")
                idx_cols = idx.get("columns", [])
                if idx_cols:
                    idx_cols_str = ", ".join([f"`{col}`" for col in idx_cols])
                    column_defs.append(f"{idx_type} {idx_name}({idx_cols_str})")

        # 添加表选项
        engine = kwargs.get("engine", "InnoDB")
        charset = kwargs.get("charset", "utf8")
        collate = kwargs.get("collate", "utf8_general_ci")

        sql = (f"CREATE TABLE {'IF NOT EXISTS ' if kwargs.get('if_not_exists', True) else ''}`{tablename}` (\n"
               f"  {',  '.join(column_defs)}\n"
               f") ENGINE={engine} DEFAULT CHARSET={charset} COLLATE={collate}")

        return sql


class MySQLQueryBuilder(QueryBuilder):
    """优化后的MySQL查询构建器实现"""

    def __init__(self, logger: Logger = None):
        """
        初始化MySQL查询构建器

        Args:
            logger: 日志记录器
        """
        self.logger = logger

    @staticmethod
    def _is_function_call(expression: str) -> bool:
        """
        检查表达式是否为函数调用

        Args:
            expression: 表达式字符串

        Returns:
            是否为函数调用
        """
        # 移除空格并转为大写
        expr = expression.strip().upper()

        # 检查是否包含括号
        if '(' not in expr or ')' not in expr:
            return False

        # 提取函数名
        func_name = expr.split('(')[0].strip()

        # 检查是否为已知函数
        return func_name in AGGREGATE_FUNCTIONS or func_name in SQL_FUNCTIONS

    @staticmethod
    def _is_expression(field: str) -> bool:
        """
        检查字段是否为复杂表达式

        Args:
            field: 字段字符串

        Returns:
            是否为表达式
        """
        field = field.strip()

        # 检查是否包含函数调用
        if MySQLQueryBuilder._is_function_call(field):
            return True

        # 检查是否包含运算符
        operators = ['+', '-', '*', '/', '%', '||']
        if any(op in field for op in operators):
            return True

        # 检查是否为CASE表达式
        if field.upper().startswith('CASE'):
            return True

        # 检查是否包含子查询
        if '(' in field and 'SELECT' in field.upper():
            return True

        return False

    @staticmethod
    def _parse_function_expression(expression: str) -> Tuple[str, List[str]]:
        """
        解析函数表达式，提取函数名和参数

        Args:
            expression: 函数表达式

        Returns:
            (函数名, 参数列表)
        """
        expression = expression.strip()

        # 找到第一个括号的位置
        paren_pos = expression.find('(')
        if paren_pos == -1:
            return expression, []

        func_name = expression[:paren_pos].strip()

        # 提取括号内的内容
        inner = expression[paren_pos + 1:-1].strip()

        if not inner:
            return func_name, []

        # 简单的参数分割（不处理嵌套括号）
        params = [param.strip() for param in inner.split(',')]

        return func_name, params

    def escape_identifier(self, identifier: str) -> str:
        """
        智能转义标识符，支持聚合函数、表达式等

        Args:
            identifier: 标识符字符串

        Returns:
            转义后的标识符
        """
        if not identifier:
            return identifier

        identifier = identifier.strip()

        # 处理星号
        if identifier == '*':
            return '*'

        # 处理已经包含反引号的标识符
        if identifier.startswith('`') and identifier.endswith('`'):
            return identifier

        # 处理函数调用和表达式
        if self._is_expression(identifier):
            return self._escape_expression(identifier)

        # 处理复合标识符 (table.column)
        if '.' in identifier and not self._is_function_call(identifier):
            parts = identifier.split('.')
            escaped_parts = []
            for part in parts:
                part = part.strip()
                if part == '*':
                    escaped_parts.append('*')
                elif part and not part.startswith('`'):
                    escaped_parts.append(f'`{part.replace("`", "``")}`')
                else:
                    escaped_parts.append(part)
            return '.'.join(escaped_parts)

        # 处理普通标识符
        if re.match(r'^[a-zA-Z_][a-zA-Z0-9_]*$', identifier):
            return f'`{identifier}`'

        # 处理包含特殊字符的标识符
        return f'`{identifier.replace("`", "``")}`'

    def _escape_expression(self, expression: str) -> str:
        """
        转义复杂表达式

        Args:
            expression: 表达式字符串

        Returns:
            转义后的表达式
        """
        expression = expression.strip()

        # 处理函数调用
        if self._is_function_call(expression):
            func_name, params = self._parse_function_expression(expression)

            # 转义函数参数
            escaped_params = []
            for param in params:
                param = param.strip()
                if param == '*':
                    escaped_params.append('*')
                elif param.isdigit() or param.replace('.', '').isdigit():
                    # 数字字面量不需要转义
                    escaped_params.append(param)
                elif param.startswith("'") and param.endswith("'"):
                    # 字符串字面量不需要转义
                    escaped_params.append(param)
                elif self._is_function_call(param):
                    # 嵌套函数调用
                    escaped_params.append(self._escape_expression(param))
                else:
                    # 普通标识符
                    escaped_params.append(self.escape_identifier(param))

            return f"{func_name}({', '.join(escaped_params)})"

        # 处理CASE表达式
        if expression.upper().startswith('CASE'):
            # CASE表达式比较复杂，这里简化处理
            return expression

        # 处理算术表达式
        # 这里可以添加更复杂的表达式解析逻辑
        return expression

    def _build_where_clause(self, conditions: Optional[Dict]) -> Tuple[str, List]:
        """构建 WHERE 子句和参数（复用 hzgt.db._core.conditions 的共享实现）。"""
        return build_where_clause(conditions, self.escape_identifier, "%s")

    def _build_operator_clause(self, column: str, operator: str, value: Any) -> Tuple[str, List]:
        """构建单个操作符子句（共享实现，保留方法以兼容既有调用）。"""
        return build_operator_clause(column, operator, value, "%s")

    def _build_field_list(self, fields: Optional[List[str]]) -> str:
        """
        构建字段列表

        Args:
            fields: 字段列表

        Returns:
            字段列表字符串
        """
        if not fields:
            return "*"

        escaped_fields = []
        for field in fields:
            if not field:
                continue

            field = field.strip()

            # 处理别名 (field AS alias 或 field alias)
            if ' AS ' in field.upper():
                parts = re.split(r'\s+AS\s+', field, 1, re.IGNORECASE)
                if len(parts) == 2:
                    field_part = parts[0].strip()
                    alias_part = parts[1].strip()
                    escaped_field = self.escape_identifier(field_part)
                    escaped_alias = self.escape_identifier(alias_part)
                    escaped_fields.append(f"{escaped_field} AS {escaped_alias}")
                    continue

            # 检查是否有空格分隔的别名（但不是函数调用）
            parts = field.split()
            if len(parts) == 2 and not self._is_function_call(field):
                field_part = parts[0]
                alias_part = parts[1]
                escaped_field = self.escape_identifier(field_part)
                escaped_alias = self.escape_identifier(alias_part)
                escaped_fields.append(f"{escaped_field} AS {escaped_alias}")
                continue

            # 普通字段或表达式
            escaped_fields.append(self.escape_identifier(field))

        return ", ".join(escaped_fields)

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
        # 处理表名
        safe_table = self.escape_identifier(tablename)

        # 处理字段
        fields_str = self._build_field_list(fields)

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
            sql += " LIMIT %s"
            params.append(int(limit))
            if offset is not None:
                sql += " OFFSET %s"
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
        values_placeholder = "(" + ", ".join(["%s"] * len(fields)) + ")"

        # 构建批量插入的值
        values = []
        for record in records:
            record_values = [record.get(field) for field in fields]
            values.extend(record_values)

        # 处理插入选项
        ignore = kwargs.get("ignore", False)
        update_on_duplicate = kwargs.get("on_duplicate", None)

        # 构建SQL
        sql = f"INSERT {'IGNORE ' if ignore else ''}INTO {safe_table} ({fields_str}) VALUES "

        if is_batch:
            sql += ", ".join([values_placeholder] * len(records))
        else:
            sql += values_placeholder

        # 处理UPSERT
        if update_on_duplicate and isinstance(update_on_duplicate, dict):
            updates = []
            for field, value in update_on_duplicate.items():
                safe_field = self.escape_identifier(field)
                if value == "VALUES(field)":
                    updates.append(f"{safe_field}=VALUES({safe_field})")
                else:
                    updates.append(f"{safe_field}=%s")
                    values.append(value)
            if updates:
                sql += f" ON DUPLICATE KEY UPDATE {', '.join(updates)}"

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
            set_parts.append(f"{safe_field}=%s")
            set_params.append(value)

        # 构建WHERE子句
        where_clause, where_params = self._build_where_clause(conditions)

        # 构建SQL
        sql = f"UPDATE {safe_table} SET {', '.join(set_parts)}"
        params = set_params

        if where_clause:
            sql += f" WHERE {where_clause}"
            params.extend(where_params)

        # 处理LIMIT
        limit = kwargs.get("limit")
        if limit is not None:
            sql += " LIMIT %s"
            params.append(int(limit))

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

        # 处理LIMIT
        limit = kwargs.get("limit")
        if limit is not None:
            sql += " LIMIT %s"
            params.append(int(limit))

        return sql, params

    def build_create_table(self,
                           tablename: str,
                           schema: Dict[str, Any],
                           primary_key: Optional[List[str]] = None,
                           if_not_exists: bool = True,
                           **kwargs) -> str:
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
                # 简单格式: {column: "INT NOT NULL"}
                col_def = f"{self.escape_identifier(column)} {details}"
            elif isinstance(details, dict):
                # 详细格式: {column: {type: "INT", constraint: "NOT NULL"}}
                col_type = details.get("type", "VARCHAR(255)")
                constraint = details.get("constraint", "")
                col_def = f"{self.escape_identifier(column)} {col_type} {constraint}".strip()

            if col_def:
                column_defs.append(col_def)

        # 处理主键
        if primary_key:
            safe_pk = [self.escape_identifier(pk) for pk in primary_key]
            column_defs.append(f"PRIMARY KEY ({', '.join(safe_pk)})")

        # 处理索引
        indices = kwargs.get("indices", [])
        for idx in indices:
            if isinstance(idx, dict):
                idx_name = idx.get("name", "")
                idx_type = idx.get("type", "INDEX")
                idx_cols = idx.get("columns", [])
                if idx_cols:
                    safe_idx_cols = [self.escape_identifier(col) for col in idx_cols]
                    idx_name_part = f"{self.escape_identifier(idx_name)} " if idx_name else ""
                    column_defs.append(f"{idx_type} {idx_name_part}({', '.join(safe_idx_cols)})")

        # 处理表选项
        engine = kwargs.get("engine", "InnoDB")
        charset = kwargs.get("charset", "utf8")
        collate = kwargs.get("collate", "utf8_general_ci")

        sql = (f"CREATE TABLE {f'IF NOT EXISTS ' if if_not_exists else ''}{safe_table} (\n"
               f"  {',  '.join(column_defs)}\n"
               f") ENGINE={engine} DEFAULT CHARSET={charset} COLLATE={collate}")

        return sql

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
        for table, alias, join_type, join_conds in joins:
            safe_table = self.escape_identifier(table)
            join_conditions = []

            # 构建连接条件
            for main_col, join_col in join_conds.items():
                main_table_prefix = kwargs.get("main_alias", "t0")
                join_conditions.append(
                    f"{main_table_prefix}.{self.escape_identifier(main_col)}"
                    f" = "
                    f"{alias}.{self.escape_identifier(join_col)}"
                )

            join_clause = f"{join_type.value} {safe_table} AS {alias} ON {' AND '.join(join_conditions)}"
            join_clauses.append(join_clause)

        # 处理字段选择
        select_fields = []
        if fields:
            for table_alias, cols in fields.items():
                for col in cols:
                    escaped_col = self.escape_identifier(col)
                    select_fields.append(f"{table_alias}.{escaped_col} AS {table_alias}_{col}")
        else:
            # 默认选择所有字段
            select_fields.append(f"{main_alias}.*")
            for _, alias, _, _ in joins:
                select_fields.append(f"{alias}.*")

        # 构建基础查询
        sql = f"SELECT {', '.join(select_fields)} FROM {from_clause} {' '.join(join_clauses)}"
        params = []

        # 处理WHERE条件
        if conditions:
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
            sql += " LIMIT %s"
            params.append(int(limit))
            if offset is not None:
                sql += " OFFSET %s"
                params.append(int(offset))

        return sql, params

    def build_aggregate_query(self,
                              tablename: str,
                              aggregates: Dict[str, str],
                              conditions: Optional[Dict] = None,
                              group_by: Optional[List[str]] = None,
                              having: Optional[Dict] = None,
                              **kwargs) -> Tuple[str, List]:
        """
        构建聚合查询

        Args:
            tablename: 表名
            aggregates: 聚合函数字典 {别名: 聚合表达式}
            conditions: WHERE条件
            group_by: GROUP BY字段
            having: HAVING条件
            **kwargs: 其他参数

        Returns:
            (SQL语句, 参数列表)
        """
        safe_table = self.escape_identifier(tablename)

        # 构建聚合字段
        agg_fields = []
        for alias, expression in aggregates.items():
            escaped_expr = self.escape_identifier(expression)
            escaped_alias = self.escape_identifier(alias)
            agg_fields.append(f"{escaped_expr} AS {escaped_alias}")

        # 添加GROUP BY字段到SELECT中
        if group_by:
            for field in group_by:
                escaped_field = self.escape_identifier(field)
                if escaped_field not in agg_fields:
                    agg_fields.insert(0, escaped_field)

        fields_str = ", ".join(agg_fields)

        # 构建基础查询
        sql = f"SELECT {fields_str} FROM {safe_table}"
        params = []

        # 处理WHERE条件
        where_clause, where_params = self._build_where_clause(conditions)
        if where_clause:
            sql += f" WHERE {where_clause}"
            params.extend(where_params)

        # 处理GROUP BY
        if group_by:
            group_fields = [self.escape_identifier(field) for field in group_by]
            sql += f" GROUP BY {', '.join(group_fields)}"

            # 处理HAVING
            if having:
                having_clause, having_params = self._build_where_clause(having)
                if having_clause:
                    sql += f" HAVING {having_clause}"
                    params.extend(having_params)

        return sql, params


class MySQLConnectionPool(ConnectionPool):
    """简单的MySQL连接池实现"""

    def __init__(self, adapter: MySQLAdapter, max_connections: int = 5,
                 connection_timeout: int = 5, logger: Logger = None):
        """
        初始化连接池

        Args:
            adapter: MySQL适配器
            max_connections: 最大连接数
            connection_timeout: 连接超时时间(秒)
            logger: 日志记录器
        """
        self.adapter = adapter
        self.max_connections = max_connections
        self.connection_timeout = connection_timeout
        self.logger = logger

        self._pool = queue.Queue(maxsize=max_connections)  # 空闲连接
        self._created = 0  # 当前存活的连接总数（空闲 + 使用中）
        self._lock = threading.Lock()  # 保护 _created

    def get_connection(self) -> pymysql.connections.Connection:
        """获取连接（线程安全）。

        配额为空闲连接数 + 已创建连接数，最多 ``max_connections`` 个；
        无空闲连接且已达上限时，最多等待 ``connection_timeout`` 秒。
        """
        deadline = time.monotonic() + self.connection_timeout

        while True:
            # 1. 先尝试空闲连接
            try:
                conn = self._pool.get_nowait()
            except queue.Empty:
                conn = None

            if conn is None:
                # 2. 未达上限则新建；否则等待空闲连接释放
                with self._lock:
                    can_create = self._created < self.max_connections
                    if can_create:
                        self._created += 1

                if can_create:
                    try:
                        conn = self.adapter.get_connection()
                    except Exception:
                        with self._lock:
                            self._created = max(0, self._created - 1)
                        raise
                    if self.logger:
                        self.logger.debug(f"创建新连接，当前存活连接: {self._created}")
                    return conn

                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    if self.logger:
                        self.logger.error("连接池已满，无法创建新连接")
                    raise RuntimeError("连接池已满，无法获取连接")
                try:
                    conn = self._pool.get(timeout=remaining)
                except queue.Empty:
                    if self.logger:
                        self.logger.error("连接池已满，无法创建新连接")
                    raise RuntimeError("连接池已满，无法获取连接")

            # 3. 校验取出的连接
            try:
                conn.ping(reconnect=True)
                if self.logger:
                    self.logger.debug("从连接池获取连接")
                return conn
            except pymysql.Error:
                # 连接已失效：销毁并扣减存活计数，继续下一轮
                if self.logger:
                    self.logger.debug("连接池中的连接无效，销毁后重试")
                try:
                    conn.close()
                except (pymysql.Error, OSError):
                    pass
                with self._lock:
                    self._created = max(0, self._created - 1)

    def release_connection(self, connection: pymysql.connections.Connection):
        """释放连接回池；无效连接会被关闭并扣减存活计数。"""
        if connection is None:
            return

        if connection.open:
            try:
                connection.ping(reconnect=True)
                self._pool.put_nowait(connection)
                if self.logger:
                    self.logger.debug("连接释放回连接池")
                return
            except pymysql.Error:
                if self.logger:
                    self.logger.debug("无效连接已关闭")
            except queue.Full:
                # 理论上不会发生（池容量 >= 存活上限），兜底直接关闭
                if self.logger:
                    self.logger.debug("连接池已满，直接关闭连接")

        try:
            connection.close()
        except (pymysql.Error, OSError):
            pass
        with self._lock:
            self._created = max(0, self._created - 1)

    def close_all(self):
        """关闭所有空闲连接并重置计数。"""
        while True:
            try:
                conn = self._pool.get_nowait()
            except queue.Empty:
                break
            try:
                conn.close()
            except (pymysql.Error, OSError):
                pass
        with self._lock:
            self._created = 0
        if self.logger:
            self.logger.info("所有连接已关闭")


class Mysqlop(SQLutilop):
    """MySQL操作工具"""

    def __init__(self, host: str, port: int, user: str, passwd: str, database: str = None, charset: str = "utf8mb4",
                 logger: Logger = None, autoreconnect: bool = True,
                 reconnect_retries: int = 3,
                 pool_size: int = 5, enable_history: bool = True, history_max_records: int = 100,
                 history_auto_save: bool = False, history_save_path: Optional[str] = None):
        """
        初始化MySQL操作工具

        Args:
            host: MySQL数据库地址
            port: 端口
            user: 用户名
            passwd: 密码
            database: 初始连接的数据库名(可选)
            charset: 编码 默认 UTF8
            logger: 日志记录器
            autoreconnect: 是否自动重连 默认 True
            reconnect_retries: 重连次数
            pool_size: 连接池大小
            enable_history: 是否启用SQL历史记录功能
            history_max_records: 历史记录最大数量
            history_auto_save: 是否自动保存历史记录到文件
            history_save_path: 历史记录保存路径
        """
        # 日志配置
        super().__init__(logger)

        self.adapter = MySQLAdapter(host, port, user, passwd, database, charset, self.logger)
        self.query_builder = MySQLQueryBuilder(self.logger)
        self.connection_pool = MySQLConnectionPool(self.adapter, pool_size, logger=self.logger)

        self.autoreconnect = autoreconnect
        self.reconnect_retries = reconnect_retries

        # 运行状态由协作类共享；对外仍通过 get_curdb/get_curtable 读取
        self._state = MySQLState(database)

        # 初始化SQL历史记录功能（存储与写入细节见 MySQLHistoryManager）
        self.enable_history = enable_history
        self._history_manager = MySQLHistoryManager(
            state=self._state,
            enabled=lambda: self.enable_history,
            max_records=history_max_records,
            auto_save=history_auto_save,
            save_path=history_save_path,
            logger=self.logger,
        )

        # 连接、连接池与事务
        self._conn_manager = MySQLConnectionManager(
            adapter=self.adapter,
            pool=self.connection_pool,
            logger=self.logger,
            state=self._state,
            history=self._history_manager,
            autoreconnect=autoreconnect,
            reconnect_retries=reconnect_retries,
        )

        # 底层语句执行（重试、自动提交、历史记录）
        self._executor = MySQLExecutor(
            logger=self.logger,
            state=self._state,
            history=self._history_manager,
            connection=self._conn_manager,
            autoreconnect=autoreconnect,
        )

        # 元数据与库/表管理
        self._meta = MySQLMeta(
            adapter=self.adapter,
            pool=self.connection_pool,
            builder=self.query_builder,
            logger=self.logger,
            state=self._state,
            history=self._history_manager,
            connection=self._conn_manager,
            executor=self._executor,
        )

        # 业务数据操作（增删改查、分页/分片、连接查询）
        self._data = MySQLDataAccess(
            builder=self.query_builder,
            logger=self.logger,
            state=self._state,
            executor=self._executor,
            connection=self._conn_manager,
            meta=self._meta,
        )

        self.logger.info(f'MySQL工具初始化完成 host: {host}, port: {port}, user: {user}, database: {database}')
        if self.enable_history:
            self.logger.info(f'SQL历史记录功能已启用，最大记录数: {history_max_records}')

    def _create_default_logger(self) -> Logger:
        """
        创建默认日志记录器

        Returns:
            Logger: 日志记录器实例
        """
        return set_log("hzgt.mysql", fpath="logs", fname="mysql", level=1)

    # ------------------ 字典 / JSON 式入口 ------------------
    @classmethod
    def from_dict(cls, cfg: Union[Dict[str, Any], str], connect: bool = False) -> "Mysqlop":
        """根据字典或 JSON 字符串创建实例。

        用法::

            db = Mysqlop.from_dict({"host": "127.0.0.1", "port": 3306,
                                    "user": "root", "passwd": "123456",
                                    "database": "demo"}, connect=True)
            db.apply({"action": "select", "table": "users",
                      "conditions": {"age": {"$gt": 18}}})

        配置中也允许嵌套在 ``{"mysql": {...}}`` 下。
        ``connect=True`` 时构造后立即连接。
        """
        data = load_spec(cfg)
        data = select_section(data, "mysql")
        op = cls(
            host=data.get("host", "127.0.0.1"),
            port=int(data.get("port", 3306)),
            user=data.get("user", data.get("username", "root")),
            passwd=data.get("passwd", data.get("password", "")),
            database=data.get("database", data.get("db")),
            charset=data.get("charset", "utf8mb4"),
            logger=data.get("logger"),
            autoreconnect=data.get("autoreconnect", True),
            reconnect_retries=data.get("reconnect_retries", 3),
            pool_size=data.get("pool_size", 5),
            enable_history=data.get("enable_history", True),
            history_max_records=data.get("history_max_records", 100),
            history_auto_save=data.get("history_auto_save", False),
            history_save_path=data.get("history_save_path"),
        )
        if connect or data.get("connect", False):
            op.connect()
        return op

    @classmethod
    def from_json(cls, text: str, connect: bool = False) -> "Mysqlop":
        """同 :meth:`from_dict`，显式声明入参为 JSON 字符串。"""
        return cls.from_dict(text, connect=connect)

    @classmethod
    def open(cls, cfg: Union[Dict[str, Any], str]) -> "Mysqlop":
        """构造并立即建立连接（字典 / JSON）。"""
        return cls.from_dict(cfg, connect=True)

    def apply(self, spec: Union[Dict[str, Any], str], raise_on_error: bool = False) -> Dict[str, Any]:
        """用一条字典 / JSON 完成一次数据库操作，返回统一结构。"""
        return apply_spec(self, spec, raise_on_error, dialect="mysql")

    def _record_sql_history(self, sql: str, params: Optional[Any] = None,
                            duration: float = 0.0, status: SQLExecutionStatus = SQLExecutionStatus.SUCCESS,
                            affected_rows: Optional[int] = None, result_count: Optional[int] = None,
                            error_message: Optional[str] = None, user_tag: Optional[str] = None) -> Optional[
            SQLHistoryRecord]:
        """
        记录SQL历史

        Args:
            sql: SQL语句
            params: 参数
            duration: 执行耗时
            status: 执行状态
            affected_rows: 影响行数
            result_count: 结果行数
            error_message: 错误信息
            user_tag: 用户标签

        Returns:
            历史记录对象，如果未启用历史记录则返回None
        """
        return self._history_manager.record(
            sql=sql,
            params=params,
            duration=duration,
            status=status,
            affected_rows=affected_rows,
            result_count=result_count,
            error_message=error_message,
            user_tag=user_tag,
        )

    def _record_result(self, sql: str, params: Optional[Any], start_time: float,
                       status: SQLExecutionStatus, *,
                       affected_rows: Optional[int] = None,
                       result_count: Optional[int] = None,
                       error_message: Optional[str] = None,
                       user_tag: Optional[str] = None) -> Optional[SQLHistoryRecord]:
        """统一记录一次 SQL 执行结果（成功或失败）到历史。

        委托 :meth:`MySQLHistoryManager.record_result` 计算耗时并写入。
        """
        return self._history_manager.record_result(
            sql=sql,
            params=params,
            start_time=start_time,
            status=status,
            affected_rows=affected_rows,
            result_count=result_count,
            error_message=error_message,
            user_tag=user_tag,
        )

    # ------------------ 任意 SQL 入口 ------------------
    def execute(self, sql: str, args: Optional[Union[tuple, dict, list]] = None,
                user_tag: Optional[str] = None) -> Any:
        """执行任意 SQL，返回影响行数或自增 ID。

        :param sql: 要执行的 SQL
        :param args: 参数（tuple / dict / list），按 DB-API 占位符绑定
        :param user_tag: 写入 SQL 历史时使用的业务标签（MySQL 专用）
        """
        return self._executor.execute_sql(sql, args, user_tag=user_tag)

    def executemany(self, sql: str, args_list: List[Union[tuple, dict]],
                    user_tag: Optional[str] = None) -> Any:
        """批量执行 SQL，返回影响行数；空列表返回 ``None``。"""
        if not args_list:
            return None
        return self._executor.executemany_sql(sql, args_list, user_tag=user_tag)

    # ------------------ 内部核心SQL执行方法 ------------------
    def _execute_sql(self, sql: str, args: Optional[Union[tuple, dict, list]] = None,
                     user_tag: Optional[str] = None, return_last_id: bool = False,
                     return_affected: bool = False) -> Any:
        """执行任意 SQL（委托 :class:`MySQLExecutor`）。

        参数与返回值含义见 :meth:`MySQLExecutor.execute_sql`。
        """
        return self._executor.execute_sql(
            sql, args, user_tag=user_tag,
            return_last_id=return_last_id, return_affected=return_affected)

    def _query_sql(self, sql: str, args: Optional[Union[tuple, dict, list]] = None,
                   bool_dict: bool = False, size: Optional[int] = None,
                   user_tag: Optional[str] = None) -> Union[List[Dict[str, Any]], Dict[str, Any]]:
        """执行查询（委托 :class:`MySQLExecutor`）。"""
        return self._executor.query_sql(
            sql, args, bool_dict=bool_dict, size=size, user_tag=user_tag)

    def _query_one(self, sql: str, args: Optional[Union[tuple, dict, list]] = None,
                   user_tag: Optional[str] = None) -> Optional[Dict[str, Any]]:
        """查询单条记录（委托 :class:`MySQLExecutor`）。"""
        return self._executor.query_one(sql, args, user_tag=user_tag)

    def _executemany_sql(self, sql: str, args_list: List[Union[tuple, dict]],
                         user_tag: Optional[str] = None) -> Any:
        """批量执行 SQL（委托 :class:`MySQLExecutor`）。"""
        return self._executor.executemany_sql(sql, args_list, user_tag=user_tag)

    # ------------------ 连接管理方法 ------------------

    def __enter__(self):
        """上下文管理器入口"""
        self.connect()
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        """上下文管理器出口"""
        if exc_type is not None:
            self.logger.error(f"发生异常: {exc_val}")
            self.rollback()
        elif self._state.in_transaction:
            self.commit()
        self.close()

    def connect(self):
        """建立数据库连接（委托 :class:`MySQLConnectionManager`）。"""
        self._conn_manager.connect()

    def start(self):
        """建立数据库连接（``connect`` 的别名）。"""
        self._conn_manager.start()

    def _ensure_connection(self):
        """确保数据库连接有效（委托 :class:`MySQLConnectionManager`）。"""
        self._conn_manager.ensure_connection()

    def close(self):
        """关闭数据库连接（委托 :class:`MySQLConnectionManager`）。"""
        self._conn_manager.close()

    def disconnect(self):
        """关闭数据库连接（``close`` 的别名）。"""
        self._conn_manager.disconnect()

    def commit(self):
        """提交事务（委托 :class:`MySQLConnectionManager`）。"""
        self._conn_manager.commit()

    def rollback(self):
        """回滚事务（委托 :class:`MySQLConnectionManager`）。"""
        self._conn_manager.rollback()

    def _begin_transaction(self):
        """开始事务（委托 :class:`MySQLConnectionManager`）。"""
        self._conn_manager.begin_transaction()

    def _end_transaction(self, commit: bool = True):
        """结束事务（委托 :class:`MySQLConnectionManager`）。"""
        self._conn_manager.end_transaction(commit)

    @contextmanager
    def transaction(self):
        """事务上下文管理器。

        委托 :meth:`MySQLConnectionManager.transaction`；异常时回滚并包装为
        :class:`RuntimeError`。``with db.transaction():`` 用法不变。
        """
        with self._conn_manager.transaction():
            yield

    # ------------------ 流式查询方法 ------------------

    def _stream_query(self, sql: str, args: Optional[Union[tuple, dict, list]] = None,
                      size: int = 5000, bool_dict: bool = False,
                      use_server_side_cursor: bool = True,
                      use_query_cache: bool = True,
                      user_tag: Optional[str] = None) -> Generator[
            Union[Dict[str, Any], Dict[str, List]], None, None]:
        """流式执行查询（委托 :class:`MySQLExecutor`）。

        Returns:
            生成器：``bool_dict=False`` 时逐行 yield 记录字典；
            ``bool_dict=True`` 时逐批 yield 列式字典。
        """
        return self._executor.stream_query(
            sql=sql, args=args, size=size, bool_dict=bool_dict,
            use_server_side_cursor=use_server_side_cursor,
            use_query_cache=use_query_cache, user_tag=user_tag)

    # ------------------ 业务方法 ------------------
    def select_db(self, dbname: str):
        """选择数据库（委托 :class:`MySQLMeta`）。"""
        self._meta.select_db(dbname)

    def select_table(self, tablename: str):
        """记录当前表（委托 :class:`MySQLMeta`）。"""
        self._meta.select_table(tablename)

    def get_curdb(self) -> str:
        """获取当前数据库名（委托 :class:`MySQLMeta`）。"""
        return self._meta.get_curdb()

    def get_curtable(self) -> str:
        """获取当前表名（委托 :class:`MySQLMeta`）。"""
        return self._meta.get_curtable()

    def get_curuser(self) -> List[Dict[str, Any]]:
        """获取当前用户（委托 :class:`MySQLMeta`）。"""
        return self._meta.get_curuser()

    def get_version(self) -> List[Dict[str, Any]]:
        """获取数据库版本（委托 :class:`MySQLMeta`）。"""
        return self._meta.get_version()

    def get_all_db(self) -> List[str]:
        """获取所有数据库名（委托 :class:`MySQLMeta`）。"""
        return self._meta.get_all_db()

    def get_all_nonsys_db(self) -> List[str]:
        """获取非系统数据库名（委托 :class:`MySQLMeta`）。"""
        return self._meta.get_all_nonsys_db()

    def get_tables(self, dbname: str = "") -> List[str]:
        """获取表名列表（委托 :class:`MySQLMeta`）。"""
        return self._meta.get_tables(dbname)

    def table_exists(self, tablename: str) -> bool:
        """判断表是否存在（委托 :class:`MySQLMeta`）。"""
        return self._meta.table_exists(tablename)

    def get_columns(self, tablename: str) -> List[str]:
        """获取列名列表（委托 :class:`MySQLMeta`）。"""
        return self._meta.get_columns(tablename)

    def get_table_index(self, tablename: str = '') -> List[Dict[str, Any]]:
        """获取索引信息（委托 :class:`MySQLMeta`）。"""
        return self._meta.get_table_index(tablename)

    def create_db(self, dbname: str, bool_autoselect: bool = True):
        """创建数据库（委托 :class:`MySQLMeta`）。"""
        self._meta.create_db(dbname, bool_autoselect)

    def drop_db(self, dbname: str):
        """删除数据库（委托 :class:`MySQLMeta`）。"""
        self._meta.drop_db(dbname)

    def create_table(self, tablename: str, attr_dict: Dict[str, str], primary_key: List[str] = None,
                     bool_id: bool = True, bool_autoselect: bool = True, **kwargs):
        """创建表（委托 :class:`MySQLMeta`）。参数名 ``attr_dict`` 保持不变。"""
        return self._meta.create_table(tablename, attr_dict, primary_key,
                                       bool_id, bool_autoselect, **kwargs)

    def drop_table(self, tablename: str = '', if_exists: bool = True):
        """删除表（委托 :class:`MySQLMeta`）。"""
        self._meta.drop_table(tablename, if_exists)

    def insert(self, tablename: str = '', record: Union[Dict[str, Any], List[Dict[str, Any]]] = None,
               ignore_duplicates: bool = False, return_id: bool = False, **kwargs):
        """插入数据（委托 :class:`MySQLDataAccess`）。"""
        return self._data.insert(tablename, record,
                                 ignore_duplicates=ignore_duplicates,
                                 return_id=return_id, **kwargs)

    def select(self, tablename: str = "", conditions: Dict = None,
               order: Dict[str, bool] = None, fields: List[str] = None,
               group_by: List[str] = None,
               limit: int = None, offset: int = None, bool_dict: bool = False,
               stream: bool = False, size: int = 5000,
               use_index_hint: bool = False, use_server_side_cursor: bool = True,
               use_query_cache: bool = True,
               user_tag: Optional[str] = None, **kwargs) -> Union[
            list[dict[str, Any]], dict[str, Any], Generator[dict[str, Any], None, None]]:
        """查询数据（委托 :class:`MySQLDataAccess`）。"""
        return self._data.select(
            tablename=tablename, conditions=conditions, order=order,
            fields=fields, group_by=group_by, limit=limit, offset=offset,
            bool_dict=bool_dict, stream=stream, size=size,
            use_index_hint=use_index_hint,
            use_server_side_cursor=use_server_side_cursor,
            use_query_cache=use_query_cache, user_tag=user_tag, **kwargs)

    def update(self, tablename: str = '', update_values: Dict[str, Any] = None,
               conditions: Dict = None, **kwargs):
        """更新数据（委托 :class:`MySQLDataAccess`），返回影响行数。"""
        return self._data.update(tablename, update_values,
                                 conditions=conditions, **kwargs)

    def delete(self, tablename: str = '', conditions: Dict = None, **kwargs):
        """删除数据（委托 :class:`MySQLDataAccess`），返回删除行数。"""
        return self._data.delete(tablename, conditions=conditions, **kwargs)

    def purge(self, tablename: str = ''):
        """清空表数据（委托 :class:`MySQLDataAccess`）。"""
        self._data.purge(tablename)

    def paginate(self, tablename: str = "", conditions: Dict = None,
                 fields: List[str] = None, order: Dict[str, bool] = None,
                 page: int = 1, page_size: int = 100) -> Tuple[List[Dict[str, Any]], int]:
        """分页查询（委托 :class:`MySQLDataAccess`）。"""
        return self._data.paginate(tablename, conditions, fields, order, page, page_size)

    def analyze_query(self, sql: str, args: Optional[Union[tuple, dict, list]] = None) -> Dict[str, Any]:
        """分析查询执行计划（委托 :class:`MySQLDataAccess`）。"""
        return self._data.analyze_query(sql, args)

    def shard_query(self, tablename: str, id_field: str,
                    conditions: Dict = None, fields: List[str] = None,
                    shard_size: int = 10000, process_func: Callable = None):
        """分片查询（委托 :class:`MySQLDataAccess`）。"""
        return self._data.shard_query(tablename, id_field, conditions, fields,
                                      shard_size, process_func)

    def join(self, main_table: str, joins: List[Tuple[str, str, JoinType, Dict[str, str]]],
             conditions: Dict = None, fields: Dict[str, List[str]] = None,
             order: Dict[str, bool] = None, limit: int = None, offset: int = None,
             bool_dict: bool = False, **kwargs):
        """连接查询（委托 :class:`MySQLDataAccess`）。"""
        return self._data.join(main_table, joins, conditions=conditions,
                               fields=fields, order=order, limit=limit,
                               offset=offset, bool_dict=bool_dict, **kwargs)

    def upsert(self, tablename: str, record: Dict[str, Any], unique_fields: List[str], **kwargs):
        """更新插入（委托 :class:`MySQLDataAccess`）。"""
        return self._data.upsert(tablename, record, unique_fields, **kwargs)

    def batch_insert(self, tablename: str, records: List[Dict[str, Any]],
                     size: int = 1000, atomic: bool = True, **kwargs):
        """批量插入（委托 :class:`MySQLDataAccess`）。"""
        return self._data.batch_insert(tablename, records, size=size,
                                       atomic=atomic, **kwargs)

    def change_passwd(self, username: str, new_password: str, host: str = "localhost"):
        """修改密码（委托 :class:`MySQLMeta`）。"""
        self._meta.change_passwd(username, new_password, host)

    def get_permissions(self):
        """获取当前用户权限（委托 :class:`MySQLMeta`）。"""
        return self._meta.get_permissions()

    def _escape_identifier(self, identifier: str) -> str:
        """转义标识符（委托 :class:`MySQLMeta`）。"""
        return self._meta.escape_identifier(identifier)

    # ------------------ SQL历史记录查询方法 ------------------
    def get_all_sql_history(self) -> List[Dict[str, Any]]:
        """
        获取所有SQL历史记录的字典列表

        返回格式示例:
        [
            {
                "id": 1,
                "sql": "SELECT * FROM users",
                "params": None,
                "execution_time": "2025-05-15T10:30:45",
                "duration": 0.12,
                "status": "success",
                "affected_rows": None,
                "result_count": 50,
                "error_message": None,
                "database": "test_db",
                "table": "users",
                "operation_type": "SELECT",
                "user_tag": "user_query"
            },
            ...
        ]

        Returns:
            所有SQL历史记录的字典列表
        """
        if not self._history_manager.enabled:
            return []

        return [record.to_dict() for record in self._history_manager.get_all_records()]

    def get_sql_history_statistics(self) -> Dict[str, Any]:
        """
        获取SQL历史记录的统计信息

        返回格式:
        {
            'total_records': 100,
            'operation_stats': {
                'SELECT': 60,
                'INSERT': 20,
                'UPDATE': 15,
                'DELETE': 5
            },
            'status_stats': {
                'success': 90,
                'error': 10
            },
            'avg_duration': 0.25,
            'total_duration': 25.0,
            'date_range': {
                'earliest': "2025-05-01T08:00:00",
                'latest': "2025-05-15T18:30:00"
            }
        }

        Returns:
            SQL历史记录的统计信息字典
        """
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

    # ------------------ SQL历史记录管理方法 ------------------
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
        if not self._history_manager.enabled:
            raise RuntimeError("SQL历史记录功能未启用")

        self._history_manager.save_to_file(file_path)
        self.logger.info(f"SQL历史记录已导出到: {file_path}")

    def import_sql_history(self, file_path: str):
        """
        从文件导入SQL历史记录

        Args:
            file_path: 导入文件路径
        """
        if not self._history_manager.enabled:
            raise RuntimeError("SQL历史记录功能未启用")

        self._history_manager.load_from_file(file_path)
        self.logger.info(f"已从文件导入SQL历史记录: {file_path}")

    def enable_sql_history_auto_save(self, save_path: str):
        """
        启用SQL历史记录自动保存

        Args:
            save_path: 保存文件路径
        """
        if not self._history_manager.enabled:
            raise RuntimeError("SQL历史记录功能未启用")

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
