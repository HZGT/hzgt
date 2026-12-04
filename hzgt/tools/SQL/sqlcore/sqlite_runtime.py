# -*- coding: utf-8 -*-
"""``SQLiteop`` 的内部协作类。

``SQLiteop`` 只保留对外入口与委托逻辑，具体职责由这里的协作类承担：

- :class:`SQLiteState`：``SQLiteop`` 与各协作者共享的可变运行状态；
- :class:`SQLiteHistoryManager`：SQL 历史记录（写入、查询、统计、导入导出）；
- :class:`SQLiteConnectionManager`：持久连接、读写连接获取与嵌套事务；
- :class:`SQLiteExecutor`：单条 / 批量语句执行与历史记录；
- :class:`SQLiteMeta`：表名、列、建表删表与迁移等元数据操作；
- :class:`SQLiteDataAccess`：字典式增删改查、分页、upsert、批量插入；
- :class:`SQLiteMaintenance`：WAL、CSV 导入导出、脚本执行与备份。

``SQLiteop`` 通过组合而不是继承使用这些协作者，因此构造参数和全部公开
方法签名保持不变；外部代码依旧只 import ``SQLiteop``。
"""

import csv
import sqlite3
import time
from contextlib import contextmanager
from logging import Logger
from typing import Any, Dict, List, Optional, Tuple, Union

from ....exceptions import SQLExecutionError
from .common import SQLExecutionStatus, JoinType
from .sqlhistory import SQLHistory, SQLHistoryRecord, SQLHistoryManager

# 读取型语句前缀：execute 对这些语句返回结果集，其余返回影响行数
_READ_SQL_PREFIXES = ('SELECT', 'PRAGMA', 'WITH', 'EXPLAIN', 'DESCRIBE')


class SQLiteState:
    """``SQLiteop`` 与各协作类共享的可变运行状态。

    把持久连接、当前表与事务标记集中到一处，避免协作类各自持有一份
    互相不同步的副本。

    Args:
        db_name: SQLite 数据库文件路径。
    """

    def __init__(self, db_name: str):
        # 数据库文件路径；同时作为历史记录的 database 字段
        self.db_name = db_name
        self.selected_db = db_name
        # 当前选中的表（对应旧实现的 __selected_table）
        self.selected_table: Optional[str] = None
        # 事务 / ``with`` 上下文期间复用的持久连接
        self.connection: Optional[sqlite3.Connection] = None
        self.in_transaction: bool = False
        # 嵌套事务层数，0 表示不在事务中
        self.transaction_level: int = 0


class SQLiteHistoryManager(SQLHistoryManager):
    """SQLite 历史记录协作类（通用实现的方言别名）。"""

class SQLiteConnectionManager:
    """连接与事务协作类。

    SQLite 没有连接池：事务或 ``with`` 上下文期间复用一条持久连接，
    其余语句每次向适配器申请一条短连接，用完立即关闭。嵌套事务用
    ``transaction_level`` 计数，只有最外层结束时才真正提交 / 回滚。

    Args:
        adapter: SQLite 适配器（提供建连、关连能力）。
        logger: 日志记录器。
        state: 共享运行状态。
        history: 历史记录协作者。
    """

    def __init__(self, adapter, logger: Optional[Logger],
                 state: SQLiteState, history: SQLiteHistoryManager):
        self._adapter = adapter
        self._logger = logger
        self._state = state
        self._history = history

    def connect(self) -> sqlite3.Connection:
        """建立（或复用）持久连接，供事务与 ``with`` 上下文使用。"""
        if self._state.connection is None:
            self._state.connection = self._adapter.get_connection()
            # 记录连接历史；SQLite 的“连接串”就是数据库文件路径
            self._history.record(
                sql=f"sqlite3 {self._state.db_name}",
                params={"path": self._state.db_name},
                user_tag="数据库连接",
            )
            self._logger.debug(f"SQLite持久连接已建立: {self._state.db_name}")
        return self._state.connection

    def close(self) -> None:
        """关闭持久连接；存在未提交事务时先回滚。"""
        connection = self._state.connection
        if connection is None:
            return
        try:
            if self._state.in_transaction:
                self.rollback()
            self._history.record(
                sql=f"-- DISCONNECT: {self._state.db_name}",
                params={"path": self._state.db_name},
                user_tag="数据库断开连接",
            )
        finally:
            self._adapter.close_connection(connection)
            self._state.connection = None
            self._state.in_transaction = False
            self._state.transaction_level = 0

    def commit(self) -> None:
        """提交持久连接上的事务，并结束事务状态。"""
        connection = self._state.connection
        if connection is None:
            return
        connection.commit()
        if self._state.in_transaction:
            self._state.in_transaction = False
            self._state.transaction_level = 0
            self._history.record(sql="COMMIT TRANSACTION", user_tag="事务提交")
            self._logger.debug("事务已提交")

    def rollback(self) -> None:
        """回滚持久连接上的事务，并结束事务状态。"""
        connection = self._state.connection
        if connection is None:
            return
        connection.rollback()
        if self._state.in_transaction:
            self._state.in_transaction = False
            self._state.transaction_level = 0
            self._history.record(sql="ROLLBACK TRANSACTION", user_tag="事务回滚")
            self._logger.debug("事务已回滚")

    def begin_transaction(self) -> None:
        """开始事务；已在事务中时只增加嵌套层数。"""
        connection = self.connect()
        if self._state.in_transaction:
            self._state.transaction_level += 1
            return
        connection.execute("BEGIN")
        self._state.in_transaction = True
        self._state.transaction_level = 1
        self._logger.debug("开始新事务")

    def end_transaction(self, commit: bool = True) -> None:
        """结束事务；只有最外层结束时才提交或回滚。"""
        if not self._state.in_transaction or self._state.connection is None:
            return
        self._state.transaction_level = max(0, self._state.transaction_level - 1)
        if self._state.transaction_level > 0:
            return
        if commit:
            self.commit()
        else:
            self.rollback()

    @contextmanager
    def transaction(self):
        """事务上下文管理器，异常时回滚并包装为 ``SQLExecutionError``。

        ``with db.transaction():`` 的用法不变；嵌套时异常会回滚整个最外层
        事务（与旧实现一致，SQLite 未使用 savepoint）。
        """
        self.begin_transaction()
        try:
            yield
        except Exception as e:
            self.end_transaction(commit=False)
            raise SQLExecutionError(e) from e
        else:
            self.end_transaction(commit=True)

    def acquire(self) -> Tuple[sqlite3.Connection, bool]:
        """返回 ``(连接, 是否由本次调用负责关闭)``。

        事务中复用持久连接；非事务场景每次新建短连接。
        """
        if self._state.in_transaction and self._state.connection is not None:
            return self._state.connection, False
        return self._adapter.get_connection(), True

    def release(self, connection: sqlite3.Connection, owned: bool) -> None:
        """释放 :meth:`acquire` 返回的连接，仅关闭由本次调用创建的连接。"""
        if owned and connection is not None:
            self._adapter.close_connection(connection)


class SQLiteExecutor:
    """底层语句执行协作类。

    负责单条 / 批量 / 查询 SQL 的执行、自动提交与历史记录；不负责 SQL
    文本构建，也不关心业务语义。

    Args:
        adapter: SQLite 适配器（实际执行 SQL）。
        logger: 日志记录器。
        state: 共享运行状态。
        history: 历史记录协作者。
        connection: 连接管理协作者。
    """

    def __init__(self, adapter, logger: Optional[Logger], state: SQLiteState,
                 history: SQLiteHistoryManager,
                 connection: SQLiteConnectionManager):
        self._adapter = adapter
        self._logger = logger
        self._state = state
        self._history = history
        self._conn = connection

    def execute(self, sql: str, args: Optional[Union[tuple, dict, list]] = None,
                user_tag: Optional[str] = None, return_last_id: bool = False,
                return_affected: bool = False) -> Any:
        """执行任意 SQL。

        非事务模式下，写入 / DDL 执行成功后立即提交。

        Args:
            sql: SQL 语句。
            args: 参数。
            user_tag: 历史记录标签。
            return_last_id: 为 ``True`` 时返回最后插入的 rowid。
            return_affected: 为 ``True`` 时返回影响行数。

        Returns:
            读取型语句返回结果列表；写入 / DDL 返回影响行数；
            指定 ``return_last_id`` 时返回 rowid。

        Raises:
            SQLExecutionError: 执行失败。
        """
        start_time = time.time()
        connection, owned = self._conn.acquire()
        is_read = sql.lstrip().upper().startswith(_READ_SQL_PREFIXES)
        try:
            results, rowcount = self._adapter.execute_query(connection, sql, args)
            # 事务中由调用方统一提交
            if not self._state.in_transaction:
                connection.commit()

            self._history.record_result(
                sql=sql, params=args, start_time=start_time,
                status=SQLExecutionStatus.SUCCESS,
                affected_rows=None if is_read else rowcount,
                result_count=len(results) if is_read else None,
                user_tag=user_tag,
            )

            if return_last_id:
                return self._adapter.get_last_insert_id(connection)
            if return_affected:
                return rowcount
            return results if is_read else rowcount
        except Exception as e:
            if not self._state.in_transaction:
                connection.rollback()
            self._logger.error(f"执行SQL失败: {sql} | 参数: {args} | 错误: {e}")
            self._history.record_result(
                sql=sql, params=args, start_time=start_time,
                status=SQLExecutionStatus.ERROR, error_message=str(e),
                user_tag=user_tag,
            )
            raise SQLExecutionError(e) from e
        finally:
            self._conn.release(connection, owned)

    def executemany(self, sql: str, args_list: List[Union[tuple, dict]],
                    user_tag: Optional[str] = None) -> Any:
        """批量执行 SQL，返回影响行数；空参数列表返回 ``None``。"""
        if not args_list:
            return None

        start_time = time.time()
        connection, owned = self._conn.acquire()
        cursor = None
        try:
            cursor = connection.cursor()
            cursor.executemany(sql, args_list)
            if not self._state.in_transaction:
                connection.commit()

            self._history.record_result(
                sql=sql, params=f"批量执行 {len(args_list)} 条记录",
                start_time=start_time, status=SQLExecutionStatus.SUCCESS,
                affected_rows=cursor.rowcount, user_tag=user_tag,
            )
            return cursor.rowcount
        except Exception as e:
            if not self._state.in_transaction:
                connection.rollback()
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
            self._conn.release(connection, owned)

    def query_sql(self, sql: str, args: Optional[Union[tuple, dict, list]] = None,
                  bool_dict: bool = False,
                  user_tag: Optional[str] = None) -> Union[List[Dict[str, Any]], Dict[str, Any]]:
        """执行查询，返回 ``List[dict]`` 或列式字典。

        Args:
            sql: 查询语句。
            args: 参数。
            bool_dict: ``True`` 时返回 ``{列名: [列值...]}``。
            user_tag: 历史记录标签。

        Raises:
            SQLExecutionError: 查询失败。
        """
        start_time = time.time()
        connection, owned = self._conn.acquire()
        try:
            results, _ = self._adapter.execute_query(connection, sql, args)

            self._history.record_result(
                sql=sql, params=args, start_time=start_time,
                status=SQLExecutionStatus.SUCCESS, result_count=len(results),
                user_tag=user_tag,
            )

            if bool_dict:
                if not results:
                    return {}
                return {key: [item[key] for item in results] for key in results[0]}
            return results
        except Exception as e:
            self._logger.error(f"执行查询失败: {sql} | 错误: {e}")
            self._history.record_result(
                sql=sql, params=args, start_time=start_time,
                status=SQLExecutionStatus.ERROR, error_message=str(e),
                user_tag=user_tag,
            )
            raise SQLExecutionError(e) from e
        finally:
            self._conn.release(connection, owned)

    def query_one(self, sql: str, args: Optional[Union[tuple, dict, list]] = None,
                  user_tag: Optional[str] = None) -> Optional[Dict[str, Any]]:
        """执行查询并返回第一行；无结果时返回 ``None``。"""
        results = self.query_sql(sql, args, user_tag=user_tag)
        return results[0] if results else None


class SQLiteMeta:
    """元数据与库表管理协作类。

    覆盖当前表选择、表名与列查询、建表 / 删表、加列迁移与标识符转义。
    查询与执行分别委托给 :class:`SQLiteExecutor` 和查询构建器。

    Args:
        builder: SQL 构建器（标识符转义、建表 / 删表语句）。
        logger: 日志记录器。
        state: 共享运行状态。
        executor: 语句执行协作者。
    """

    def __init__(self, builder, logger: Optional[Logger], state: SQLiteState,
                 executor: SQLiteExecutor):
        self._builder = builder
        self._logger = logger
        self._state = state
        self._executor = executor

    def select_table(self, table_name: str) -> None:
        """记录当前表，供省略 ``table_name`` 的方法使用。"""
        self._state.selected_table = table_name
        self._logger.debug(f"已记录选择表: {table_name}")

    def get_curdb(self) -> str:
        """返回当前数据库文件路径（SQLite 始终有一个库）。"""
        if not self._state.selected_db:
            raise RuntimeError("请先指定数据库文件")
        return self._state.selected_db

    def get_curtable(self) -> str:
        """返回当前表名；未选择时抛 ``RuntimeError``。"""
        if not self._state.selected_table:
            raise RuntimeError("请先选择表")
        return self._state.selected_table

    def get_tables(self) -> List[str]:
        """返回库中所有表名；空库返回 ``[]``。"""
        rows = self._executor.query_sql(
            "SELECT name FROM sqlite_master WHERE type='table'",
            user_tag="获取所有表",
        )
        return [row["name"] for row in rows]

    def table_exists(self, table_name: str) -> bool:
        """判断表是否存在。"""
        result = self._executor.query_one(
            "SELECT name FROM sqlite_master WHERE type='table' AND name=?",
            (table_name,),
            user_tag=f"检查表{table_name}是否存在",
        )
        return result is not None

    def get_columns(self, table_name: str) -> List[str]:
        """返回表的列名列表。"""
        if not table_name:
            raise ValueError("未指定表名")

        result = self._executor.query_sql(
            f"PRAGMA table_info({self.escape_identifier(table_name)})",
            user_tag=f"获取表{table_name}的列信息",
        )
        return [row["name"] for row in result]

    def column_exists(self, table_name: str, column_name: str) -> bool:
        """判断表中是否存在某列。"""
        return column_name in self.get_columns(table_name)

    def create_table(self, table_name: str, columns: Dict[str, str],
                     primary_key: Optional[List[str]] = None,
                     if_not_exists: bool = True, **kwargs) -> None:
        """创建表（可选主键、外键、索引、WITHOUT ROWID）。

        Args:
            table_name: 表名，只允许字母、数字和下划线。
            columns: 列定义 ``{列名: 类型}`` 或 ``{列名: {type, constraint}}``。
            primary_key: 主键列列表。
            if_not_exists: 是否添加 ``IF NOT EXISTS``。
            **kwargs: 传给查询构建器的其他建表选项。

        Raises:
            ValueError: 表名不合法。
            RuntimeError: 建表或建索引失败。
        """
        if not table_name or not table_name.replace("_", "").isalnum() \
                or not all(c.isascii() for c in table_name):
            self._logger.error("表名无效，只能包含字母、数字和下划线")
            raise ValueError("表名只能包含字母、数字和下划线")

        sql, index_sqls = self._builder.build_create_table(
            tablename=table_name,
            schema=columns,
            primary_key=primary_key,
            if_not_exists=if_not_exists,
            **kwargs,
        )

        try:
            self._executor.execute(sql, user_tag=f"创建表{table_name}")
            for index_sql in index_sqls:
                self._executor.execute(index_sql, user_tag=f"为表{table_name}创建索引")
            self._logger.info(f"表 {table_name} 创建成功", stacklevel=4)
            self.select_table(table_name)
        except SQLExecutionError:
            self._logger.error(f"创建表 {table_name} 失败")
            raise
        except Exception as e:
            self._logger.error(f"创建表 {table_name} 失败: {e}")
            raise RuntimeError(e) from None

    def drop_table(self, table_name: str = '', if_exists: bool = True) -> None:
        """删除表；未指定表名时使用当前表。"""
        table_name = table_name or self._state.selected_table
        if not table_name:
            raise ValueError("未指定表名")

        sql = self._builder.build_drop_table(table_name, if_exists)
        self._executor.execute(sql, user_tag=f"删除表{table_name}")
        self._logger.info(f"表 {table_name} 删除成功")

        if table_name == self._state.selected_table:
            self._state.selected_table = None

    def migrate_db(self, table_name: str, new_columns: Dict[str, str]) -> None:
        """为表补充缺失的列（已存在的列跳过）。"""
        try:
            for col, dtype in new_columns.items():
                if not self.column_exists(table_name, col):
                    self._executor.execute(
                        f"ALTER TABLE {self.escape_identifier(table_name)} "
                        f"ADD COLUMN {self.escape_identifier(col)} {dtype}",
                        user_tag=f"为表{table_name}添加列{col}",
                    )
                    self._logger.info(f"已添加列 {col} 到表 {table_name}")
        except SQLExecutionError:
            raise
        except Exception as e:
            self._logger.error(f"数据库迁移失败: {e}")
            raise RuntimeError(e) from None

    def escape_identifier(self, identifier: str) -> str:
        """转义表名 / 列名（双引号包裹）。"""
        return self._builder.escape_identifier(identifier)


class SQLiteDataAccess:
    """面向业务的数据操作协作类。

    负责 INSERT / SELECT / UPDATE / DELETE / upsert / 分页 / 批量插入 /
    连接查询；SQL 文本由查询构建器生成，执行交给 :class:`SQLiteExecutor`。

    Args:
        builder: SQL 构建器。
        logger: 日志记录器。
        state: 共享运行状态。
        executor: 语句执行协作者。
        connection: 连接管理协作者（原子批量插入事务）。
        meta: 元数据协作者。
    """

    def __init__(self, builder, logger: Optional[Logger], state: SQLiteState,
                 executor: SQLiteExecutor,
                 connection: SQLiteConnectionManager, meta: SQLiteMeta):
        self._builder = builder
        self._logger = logger
        self._state = state
        self._executor = executor
        self._conn = connection
        self._meta = meta

    def insert(self, table_name: str = '',
               record: Union[Dict[str, Any], List[Dict[str, Any]]] = None,
               return_id: bool = False, **kwargs) -> Any:
        """插入单条或多条记录。

        Args:
            table_name: 表名；省略时使用当前表。
            record: 单条记录字典或记录列表。
            return_id: 单条插入时为 ``True`` 可返回自增 ID；批量插入返回 ``None``。
            **kwargs: ``ignore/ignore_duplicates`` 等建 SQL 选项。

        Returns:
            ``return_id=True`` 时返回自增 ID，否则返回 ``None``。

        Raises:
            ValueError: 未指定表或记录为空、批量记录字段不一致。
            SQLExecutionError: 写入失败。
        """
        table_name = table_name or self._state.selected_table
        if not table_name:
            raise ValueError("未指定表名")

        if not record:
            self._logger.error("插入数据失败: record 参数不能为空")
            raise ValueError("record 参数不能为空")

        # 兼容 Mysqlop 的 ignore_duplicates 参数名
        if "ignore_duplicates" in kwargs:
            kwargs["ignore"] = kwargs.pop("ignore_duplicates")

        if isinstance(record, list):  # 批量插入
            first_keys = set(record[0].keys())
            for item in record:
                if set(item.keys()) != first_keys:
                    raise ValueError("批量插入的记录字段(键)必须完全一致")
            rows = [tuple(item.get(field) for field in record[0].keys())
                    for item in record]

            sql, _ = self._builder.build_insert(
                tablename=table_name,
                data=record[0],
                **kwargs,
            )

            self._executor.executemany(
                sql, rows, user_tag=f"批量插入数据到表{table_name}")
            self._logger.info(f"成功批量插入 {len(rows)} 条记录到表 {table_name}")

            if return_id:
                # SQLite 的 executemany 无法逐行返回自增 ID
                self._logger.warning("SQLite不支持批量插入时返回ID")
            return None

        sql, params = self._builder.build_insert(
            tablename=table_name,
            data=record,
            **kwargs,
        )
        last_id = self._executor.execute(
            sql, params, user_tag=f"插入数据到表{table_name}",
            return_last_id=return_id,
        )
        self._logger.info(f"成功插入数据到表 {table_name}")
        return last_id if return_id else None

    def select(self, table_name: str = "", conditions: Dict = None,
               order: Dict[str, bool] = None, fields: List[str] = None,
               limit: int = None, offset: int = None,
               bool_dict: bool = False, **kwargs):
        """查询数据。

        Args:
            table_name: 表名；省略时使用当前表。
            conditions: 查询条件，支持 ``$gt/$in/$or`` 等操作符。
            order: 排序条件 ``{列名: 是否升序}``。
            fields: 查询字段列表。
            limit: 限制返回记录数。
            offset: 跳过前 N 条。
            bool_dict: ``True`` 时返回列式字典。
            **kwargs: 传给查询构建器的其他选项（如 ``group_by``）。

        Returns:
            结果列表，或 ``bool_dict=True`` 时的列式字典。
        """
        table_name = table_name or self._state.selected_table
        if not table_name:
            raise ValueError("未指定表名")

        sql, params = self._builder.build_select(
            tablename=table_name,
            fields=fields,
            conditions=conditions,
            order=order,
            limit=limit,
            offset=offset,
            **kwargs,
        )
        return self._executor.query_sql(
            sql, params, bool_dict=bool_dict, user_tag=f"查询表{table_name}")

    def update(self, table_name: str = '', update_values: Dict[str, Any] = None,
               conditions: Dict = None, **kwargs):
        """更新数据，返回影响行数。"""
        table_name = table_name or self._state.selected_table
        if not table_name:
            raise ValueError("未指定表名")

        if not update_values:
            raise ValueError("update_values 不能为空")

        sql, params = self._builder.build_update(
            tablename=table_name,
            update_values=update_values,
            conditions=conditions,
            **kwargs,
        )
        affected = self._executor.execute(
            sql, params, user_tag=f"更新表{table_name}", return_affected=True)
        self._logger.info(f"更新表 {table_name} 成功")
        return affected

    def delete(self, table_name: str = '', conditions: Dict = None, **kwargs):
        """删除数据，返回删除行数。"""
        table_name = table_name or self._state.selected_table
        if not table_name:
            raise ValueError("未指定表名")

        if not conditions:
            self._logger.warning("警告: 正在执行全表删除操作!")

        sql, params = self._builder.build_delete(
            tablename=table_name,
            conditions=conditions,
            **kwargs,
        )
        affected = self._executor.execute(
            sql, params, user_tag=f"删除表{table_name}数据", return_affected=True)
        self._logger.info(f"从表 {table_name} 删除数据成功")
        return affected

    def join(self, main_table: str,
             joins: List[Tuple[str, str, JoinType, Dict[str, str]]],
             conditions: Dict = None, fields: Dict[str, List[str]] = None,
             order: Dict[str, bool] = None, limit: int = None, offset: int = None,
             bool_dict: bool = False, **kwargs):
        """执行连接查询并返回结果。"""
        sql, params = self._builder.build_join(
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

    def upsert(self, table_name: str, record: Dict[str, Any],
               unique_fields: List[str], **kwargs) -> bool:
        """存在则更新、不存在则插入。

        使用 SQLite 原生 ``INSERT ... ON CONFLICT(...) DO UPDATE``；
        若记录只包含唯一字段，则退化为 ``DO NOTHING``。

        Args:
            table_name: 表名；省略时使用当前表。
            record: 记录字典。
            unique_fields: 冲突判定字段（通常为主键或唯一索引列）。
            **kwargs: 其他建 SQL 选项。

        Returns:
            恒为 ``True``。

        Raises:
            ValueError: 未指定表、记录为空或未提供唯一字段。
            SQLExecutionError: 执行失败。
        """
        table_name = table_name or self._state.selected_table
        if not table_name:
            raise ValueError("未指定表名")
        if not record:
            raise ValueError("record 参数不能为空")
        unique_fields = list(unique_fields or [])
        if not unique_fields:
            raise ValueError("必须提供至少一个唯一字段进行upsert操作")

        updates = {key: value for key, value in record.items()
                   if key not in unique_fields}
        if updates:
            sql, params = self._builder.build_insert(
                tablename=table_name,
                data=record,
                conflict_columns=unique_fields,
                update_on_conflict=True,
                update_values=updates,
                **kwargs,
            )
        else:
            sql, params = self._builder.build_insert(
                tablename=table_name, data=record, **kwargs)
            conflict_cols = ", ".join(
                self._builder.escape_identifier(col) for col in unique_fields)
            sql += f" ON CONFLICT({conflict_cols}) DO NOTHING"

        self._executor.execute(sql, params, user_tag=f"Upsert到表{table_name}")
        self._logger.info(f"Upsert到表 {table_name} 成功")
        return True

    def paginate(self, table_name: str = "", conditions: Dict = None,
                 fields: List[str] = None, order: Dict[str, bool] = None,
                 page: int = 1, page_size: int = 100
                 ) -> Tuple[List[Dict[str, Any]], int]:
        """分页查询，返回 ``(当前页数据, 总记录数)``。"""
        table_name = table_name or self._state.selected_table
        if not table_name:
            raise ValueError("未指定表名")

        # SQLite 构建器会把字段整体转义（不做表达式识别），因此计数 SQL
        # 单独拼装，避免 COUNT(*) 被当成列名。
        safe_table = self._builder.escape_identifier(table_name)
        where_clause, count_params = self._builder._build_where_clause(conditions)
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
            table_name=table_name,
            conditions=conditions,
            fields=fields,
            order=order,
            limit=page_size,
            offset=offset,
        )
        return data, total

    def batch_insert(self, table_name: str, records: List[Dict[str, Any]],
                     batch_size: int = 1000, **kwargs) -> int:
        """分批插入，返回总插入条数。

        默认逐批提交（与旧行为一致）；传入 ``atomic=True`` 时所有批次在
        同一事务中，任一批失败整体回滚。
        """
        if not records:
            return 0

        table_name = table_name or self._state.selected_table
        if not table_name:
            raise ValueError("未指定表名")

        atomic = kwargs.pop("atomic", False)
        total = 0

        def _insert_all():
            nonlocal total
            for i in range(0, len(records), batch_size):
                batch = records[i:i + batch_size]
                self.insert(table_name, batch, **kwargs)
                total += len(batch)

        if atomic:
            with self._conn.transaction():
                _insert_all()
        else:
            _insert_all()

        return total


class SQLiteMaintenance:
    """数据库维护协作类。

    负责 WAL 模式、CSV 导入导出、SQL 脚本执行与数据库备份；这些操作
    依赖连接或文件系统，不属于纯 CRUD。

    Args:
        adapter: SQLite 适配器（脚本与备份需要原始连接）。
        logger: 日志记录器。
        state: 共享运行状态。
        executor: 语句执行协作者。
        data: 数据操作协作者（CSV 导入导出）。
        meta: 元数据协作者（列校验）。
    """

    def __init__(self, adapter, logger: Optional[Logger], state: SQLiteState,
                 executor: SQLiteExecutor, data: SQLiteDataAccess,
                 meta: SQLiteMeta):
        self._adapter = adapter
        self._logger = logger
        self._state = state
        self._executor = executor
        self._data = data
        self._meta = meta

    def enable_wal(self) -> None:
        """启用 WAL（Write-Ahead Logging）以提升并发读写性能。"""
        try:
            self._executor.execute("PRAGMA journal_mode=WAL", user_tag="启用WAL模式")
            self._logger.info("已启用 WAL 模式")
        except SQLExecutionError:
            raise
        except sqlite3.Error as e:
            self._logger.error(f"启用 WAL 模式失败: {e}")
            raise RuntimeError(e) from None

    def export_to_csv(self, table_name: str, csv_path: str) -> None:
        """将表数据导出到 CSV 文件（UTF-8，含表头）。"""
        try:
            rows = self._data.select(table_name)
            if not rows:
                self._logger.warning(f"表 {table_name} 没有数据可导出")
                return

            columns = list(rows[0].keys())
            with open(csv_path, 'w', newline='', encoding='utf-8') as f:
                writer = csv.writer(f)
                writer.writerow(columns)
                for row in rows:
                    writer.writerow([row[col] for col in columns])
            self._logger.info(f"数据已导出到 {csv_path}")
        except Exception as e:
            self._logger.error(f"导出数据失败: {e}")
            raise RuntimeError(e) from None

    def import_from_csv(self, table_name: str, csv_path: str) -> None:
        """从 CSV 文件导入数据到表；表头必须与表字段一致。"""
        try:
            with open(csv_path, 'r', encoding='utf-8') as f:
                reader = csv.reader(f)
                columns = next(reader)

                table_columns = self._meta.get_columns(table_name)
                for col in columns:
                    if col not in table_columns:
                        raise ValueError(f"列 '{col}' 不存在于表 {table_name}")

                records = []
                for row in reader:
                    record = {columns[i]: row[i] for i in range(len(columns))}
                    records.append(record)

            if records:
                self._data.batch_insert(table_name, records)

            self._logger.info(f"数据已从 {csv_path} 导入到 {table_name}")
        except (SQLExecutionError, OSError, ValueError) as e:
            self._logger.error(f"导入数据失败: {e}")
            raise RuntimeError(e) from None

    def execute_sql_script(self, script_path: str) -> None:
        """执行 SQL 脚本文件（``executescript``，执行后提交）。"""
        connection = None
        try:
            with open(script_path, 'r', encoding='utf-8') as f:
                sql_script = f.read()

            connection = self._adapter.get_connection()
            connection.executescript(sql_script)
            connection.commit()
            self._logger.info(f"已执行 SQL 脚本: {script_path}")
        except Exception as e:
            if connection:
                connection.rollback()
            self._logger.error(f"执行 SQL 脚本失败: {e}")
            raise RuntimeError(e) from None
        finally:
            if connection:
                self._adapter.close_connection(connection)

    def backup_db(self, target_db: str) -> None:
        """使用 SQLite 在线备份 API 将当前库复制到目标文件。"""
        connection = None
        target_conn = None
        try:
            connection = self._adapter.get_connection()
            target_conn = sqlite3.connect(target_db)
            with target_conn:
                connection.backup(target_conn)
            self._logger.info(f"数据库已备份到 {target_db}")
        except Exception as e:
            self._logger.error(f"备份数据库失败: {e}")
            raise RuntimeError(e) from None
        finally:
            if target_conn:
                target_conn.close()
            if connection:
                self._adapter.close_connection(connection)
