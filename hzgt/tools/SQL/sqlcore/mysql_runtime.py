# -*- coding: utf-8 -*-
"""``Mysqlop`` 的内部协作类。

``Mysqlop`` 只保留对外入口与委托逻辑，具体职责由这里的协作类承担：

- :class:`MySQLState`：``Mysqlop`` 与各协作者共享的可变运行状态；
- :class:`MySQLHistoryManager`：SQL 历史记录（写入、查询、统计、导入导出）。

后续的连接管理、语句执行、元数据与数据操作协作者也在本模块中实现，
``Mysqlop`` 通过组合而不是继承使用它们。

``pymysql`` 及游标类改为按需加载，导入模块不会拉起驱动。
"""

from __future__ import annotations

from contextlib import contextmanager
from logging import Logger
import re
import time
from typing import Any, Dict, List, Optional, Tuple, Union, Generator, Callable

from ....exceptions import SQLExecutionError
from .common import SQLExecutionStatus, JoinType
from .sqlhistory import SQLHistory, SQLHistoryRecord, SQLHistoryManager


def __getattr__(name):
    """按需加载 ``pymysql`` 相关符号（首次访问时导入并缓存）。"""
    if name == "pymysql":
        import pymysql
        globals()[name] = pymysql
        return pymysql
    if name in ("DictCursor", "SSCursor"):
        import pymysql.cursors
        value = getattr(pymysql.cursors, name)
        globals()[name] = value
        return value
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def _ensure_driver():
    """把按需加载的 pymysql 符号放入模块全局，供函数体裸名字使用。"""
    global pymysql, DictCursor, SSCursor
    pymysql = __getattr__("pymysql")
    DictCursor = __getattr__("DictCursor")
    SSCursor = __getattr__("SSCursor")


def _parse_grants(grants: List[str]) -> Dict[str, List[str]]:
    """解析 ``SHOW GRANTS`` 返回的 GRANT 语句，汇总为 ``{库名: [权限...]}``。

    从 ``Mysqlop.get_permissions`` 内部闭包提升为模块级函数，便于复用与测试。
    """
    permissions = {}
    for grant in grants:
        if not grant.startswith('GRANT '):
            continue

        # 提取权限部分和数据库名
        grant_part = grant[6:].split(' ON ', 1)
        if len(grant_part) != 2:
            continue

        privs_str, db_part = grant_part[0], grant_part[1]
        db_name = db_part.split(' TO ')[0].strip().replace('`', '')

        # 处理权限字符串
        if 'ALL PRIVILEGES' in privs_str:
            privs = ['ALL PRIVILEGES']
        else:
            privs = [p.strip() for p in privs_str.split(',')]

        # 合并到字典
        if db_name in permissions:
            permissions[db_name].extend(privs)
        else:
            permissions[db_name] = privs

    return permissions


class MySQLState:
    """``Mysqlop`` 与各协作类共享的可变运行状态。

    把连接、当前库/表、事务标记集中到一处，避免协作类各自持有一份
    互相不同步的副本。

    Args:
        database: 初始数据库名，可为 ``None``。
    """

    def __init__(self, database: Optional[str] = None):
        # 当前选中的数据库 / 表（对应旧实现的 __selected_db / __selected_table）
        self.selected_db: Optional[str] = database
        self.selected_table: Optional[str] = None
        # 当前持有的物理连接与是否处于事务中（对应旧实现的 __connection / __in_transaction）
        self.connection: Any = None
        self.in_transaction: bool = False


class MySQLHistoryManager(SQLHistoryManager):
    """MySQL 历史记录协作类（通用实现的方言别名）。"""

class MySQLConnectionManager:
    """连接、连接池与事务的协作类。

    负责从连接池取/还连接、自动重连、事务提交/回滚，并在关键节点写入
    历史记录。物理连接与事务标记保存在共享的 :class:`MySQLState` 中。

    Args:
        adapter: MySQL 适配器（提供 ``config`` 与建连能力）。
        pool: 连接池。
        logger: 日志记录器。
        state: 共享运行状态。
        history: 历史记录协作者。
        autoreconnect: 连接类错误时是否自动重连一次。
        reconnect_retries: ``connect`` 的重试次数。
    """

    def __init__(self, adapter, pool, logger: Optional[Logger],
                 state: MySQLState, history: MySQLHistoryManager,
                 autoreconnect: bool = True, reconnect_retries: int = 3):
        _ensure_driver()
        self._adapter = adapter
        self._pool = pool
        self._logger = logger
        self._state = state
        self._history = history
        self._autoreconnect = autoreconnect
        self._reconnect_retries = reconnect_retries

    def connect(self) -> None:
        """建立数据库连接；失败按 ``reconnect_retries`` 重试。"""
        for attempt in range(1, self._reconnect_retries + 1):
            try:
                if self._state.connection is not None:
                    self.close()
                self._state.connection = self._pool.get_connection()
                self._logger.info(f"MySQL连接成功(数据库: {self._state.selected_db})")

                # 记录连接历史
                if self._history.enabled:
                    # 构造完整的连接信息（密码脱敏）
                    host = self._adapter.config["host"]
                    port = self._adapter.config["port"]
                    user = self._adapter.config["user"]
                    database = self._state.selected_db or "N/A"

                    # 使用注释形式记录连接信息，明确标注这不是可执行SQL
                    connect_sql = f"mysql -h {host} -P {port} -u {user} -p -D {database}"

                    self._history.record(
                        sql=connect_sql,
                        params={"host": host, "port": port,
                                "user": user, "database": database,
                                "password": "***"},  # 密码脱敏
                        duration=0.0,
                        status=SQLExecutionStatus.SUCCESS,
                        user_tag="数据库连接"
                    )
                return
            except Exception as e:
                self._logger.error(f"连接失败(尝试 {attempt}/{self._reconnect_retries}): {e}")
                if attempt == self._reconnect_retries:
                    # 记录连接失败历史
                    if self._history.enabled:
                        host = self._adapter.config["host"]
                        port = self._adapter.config["port"]
                        user = self._adapter.config["user"]
                        database = self._state.selected_db or "N/A"

                        # 使用注释形式记录连接信息（密码脱敏）
                        connect_sql = f"-- CONNECT: mysql -h {host} -P {port} -u {user} -p*** -D {database} [FAILED]"

                        self._history.record(
                            sql=connect_sql,
                            params={"host": host, "port": port,
                                    "user": user, "database": database,
                                    "password": "***"},  # 密码脱敏
                            duration=0.0,
                            status=SQLExecutionStatus.ERROR,
                            error_message=str(e),
                            user_tag="数据库连接失败"
                        )
                    raise SQLExecutionError(
                        f"数据库连接失败, 重试{self._reconnect_retries}次后仍不可用: {e}") from e
                time.sleep(1)  # 等待后重试

    def start(self) -> None:
        """建立数据库连接（``connect`` 的别名）。"""
        self.connect()

    def ensure_connection(self) -> None:
        """确保数据库连接有效，必要时重连。"""
        if self._state.connection is None:
            self.connect()
            return

        try:
            # 检查连接是否有效
            self._state.connection.ping(reconnect=True)
        except Exception:
            if self._autoreconnect:
                self._logger.warning("连接已断开，尝试重新连接")
                self.connect()
            else:
                raise RuntimeError("数据库连接已断开，且未启用自动重连")

    def close(self) -> None:
        """关闭数据库连接并归还连接池。"""
        if self._state.connection:
            try:
                if self._state.in_transaction:
                    self._logger.warning("关闭连接时有未提交的事务，执行回滚")
                    self.rollback()

                # 记录断开连接历史
                if self._history.enabled:
                    database = self._state.selected_db or "N/A"
                    disconnect_sql = f"-- DISCONNECT: Connection to {database} closed"

                    self._history.record(
                        sql=disconnect_sql,
                        params={"database": database},
                        duration=0.0,
                        status=SQLExecutionStatus.SUCCESS,
                        user_tag="数据库断开连接"
                    )

                self._pool.release_connection(self._state.connection)
                self._logger.debug("MySQL连接已归还到连接池")
            finally:
                self._state.connection = None

    def disconnect(self) -> None:
        """关闭数据库连接（``close`` 的别名）。"""
        self.close()

    def commit(self) -> None:
        """提交事务。"""
        if self._state.connection and self._state.in_transaction:
            self._state.connection.commit()
            self._state.in_transaction = False
            self._logger.debug("事务已提交")

            # 记录事务提交历史
            if self._history.enabled:
                self._history.record(
                    sql="COMMIT TRANSACTION",
                    params=None,
                    duration=0.0,
                    status=SQLExecutionStatus.SUCCESS,
                    user_tag="事务提交"
                )

    def rollback(self) -> None:
        """回滚事务。"""
        if self._state.connection and self._state.in_transaction:
            self._state.connection.rollback()
            self._state.in_transaction = False
            self._logger.debug("事务已回滚")

            # 记录事务回滚历史
            if self._history.enabled:
                self._history.record(
                    sql="ROLLBACK TRANSACTION",
                    params=None,
                    duration=0.0,
                    status=SQLExecutionStatus.SUCCESS,
                    user_tag="事务回滚"
                )

    def begin_transaction(self) -> None:
        """开始事务。"""
        self.ensure_connection()
        if not self._state.in_transaction:
            self._state.connection.begin()
            self._state.in_transaction = True
            self._logger.debug("开始新事务")

    def end_transaction(self, commit: bool = True) -> None:
        """结束事务：``commit=True`` 提交，否则回滚。"""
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
            self.end_transaction(commit=True)
        except Exception as e:
            self.end_transaction(commit=False)
            raise SQLExecutionError(e) from e


class MySQLExecutor:
    """底层语句执行协作类。

    负责单条/批量/流式 SQL 的执行、重试、自动提交与历史记录；不负责 SQL
    文本构建，也不关心业务语义。

    Args:
        logger: 日志记录器。
        state: 共享运行状态。
        history: 历史记录协作者。
        connection: 连接管理协作者。
        autoreconnect: ``OperationalError`` 时是否重连一次。
    """

    def __init__(self, logger: Optional[Logger], state: MySQLState,
                 history: MySQLHistoryManager,
                 connection: MySQLConnectionManager,
                 autoreconnect: bool = True):
        _ensure_driver()
        self._logger = logger
        self._state = state
        self._history = history
        self._conn = connection
        self._autoreconnect = autoreconnect

    def execute_sql(self, sql: str, args: Optional[Union[tuple, dict, list]] = None,
                    user_tag: Optional[str] = None, return_last_id: bool = False,
                    return_affected: bool = False) -> Any:
        """执行任意 SQL，返回结果集 / 最后插入 ID / 影响行数。

        非事务模式下，DML 与 DDL 执行成功后自动提交。

        Args:
            sql: SQL 语句。
            args: 参数。
            user_tag: 历史记录标签。
            return_last_id: 为 ``True`` 时返回 ``lastrowid``。
            return_affected: 为 ``True`` 时返回影响行数。

        Raises:
            SQLExecutionError: 执行失败（重试后仍失败或非连接类错误）。
        """
        start_time = time.time()
        status = SQLExecutionStatus.SUCCESS
        last_id = None

        for attempt in range(2):  # 最多重试1次
            try:
                self._conn.ensure_connection()
                cursor = self._state.connection.cursor()
                try:
                    affected_rows = cursor.execute(sql, args)
                    # 非事务模式下，DML 与 DDL 执行后统一提交（DDL 在 MySQL 中隐式提交）
                    if not self._state.in_transaction and sql.strip().upper().startswith(
                            ('INSERT', 'UPDATE', 'DELETE', 'REPLACE',
                             'CREATE', 'DROP', 'ALTER', 'TRUNCATE', 'RENAME')):
                        self._state.connection.commit()

                    result = cursor.fetchall()

                    # 获取最后插入的ID
                    if return_last_id:
                        last_id = cursor.lastrowid

                    # 记录成功的SQL历史
                    self._history.record_result(
                        sql=sql, params=args, start_time=start_time,
                        status=status, affected_rows=affected_rows,
                        result_count=len(result) if result else None,
                        user_tag=user_tag)

                    if return_last_id:
                        return last_id
                    if return_affected:
                        return affected_rows
                    return result
                finally:
                    cursor.close()
            except pymysql.OperationalError as e:
                if attempt == 0 and self._autoreconnect:
                    self._logger.warning(f"执行SQL失败, 尝试重新连接: {e}")
                    self._conn.connect()
                    continue
                if not self._state.in_transaction:
                    self._state.connection.rollback()
                self._logger.error(f"执行SQL失败: {sql} | 参数: {args}")

                # 记录失败的SQL历史
                self._history.record_result(
                    sql=sql, params=args, start_time=start_time,
                    status=SQLExecutionStatus.ERROR, error_message=str(e),
                    user_tag=user_tag)

                raise SQLExecutionError(e) from e
            except Exception as e:
                if not self._state.in_transaction:
                    self._state.connection.rollback()
                self._logger.error(f"执行SQL时发生错误: {e}")

                # 记录失败的SQL历史
                self._history.record_result(
                    sql=sql, params=args, start_time=start_time,
                    status=SQLExecutionStatus.ERROR, error_message=str(e),
                    user_tag=user_tag)

                raise SQLExecutionError(e) from e

    def query_sql(self, sql: str, args: Optional[Union[tuple, dict, list]] = None,
                  bool_dict: bool = False, size: Optional[int] = None,
                  user_tag: Optional[str] = None) -> Union[List[Dict[str, Any]], Dict[str, Any]]:
        """执行查询，返回 ``List[dict]`` 或列式字典。

        Args:
            sql: 查询语句。
            args: 参数。
            bool_dict: ``True`` 时返回 ``{列名: [列值...]}``。
            size: 分批读取大小；``None`` 时一次性读取。
            user_tag: 历史记录标签。

        Raises:
            SQLExecutionError: 查询失败。
        """
        start_time = time.time()
        status = SQLExecutionStatus.SUCCESS

        self._conn.ensure_connection()
        cursor = None
        try:
            cursor = self._state.connection.cursor(DictCursor)
            cursor.execute(sql, args)

            if size is None:
                # 原有行为，一次获取所有结果
                result = list(cursor.fetchall())
            else:
                # 分批获取
                result = []
                while True:
                    batch = cursor.fetchmany(size)
                    if not batch:
                        break
                    result.extend(batch)

            result_count = len(result)

            # 记录成功的SQL历史
            self._history.record_result(
                sql=sql, params=args, start_time=start_time, status=status,
                result_count=result_count, user_tag=user_tag)

            if bool_dict and result:
                return {key: [item[key] for item in result] for key in result[0]}
            return result
        except Exception as e:
            self._logger.error(f"执行查询失败: {sql} | {e}")

            # 记录失败的SQL历史
            self._history.record_result(
                sql=sql, params=args, start_time=start_time,
                status=SQLExecutionStatus.ERROR, error_message=str(e),
                user_tag=user_tag)

            raise SQLExecutionError(e) from e
        finally:
            if cursor:
                cursor.close()

    def query_one(self, sql: str, args: Optional[Union[tuple, dict, list]] = None,
                  user_tag: Optional[str] = None) -> Optional[Dict[str, Any]]:
        """执行查询并返回第一行；无结果时返回 ``None``。"""
        results = self.query_sql(sql, args, user_tag=user_tag)
        return results[0] if results else None

    def executemany_sql(self, sql: str, args_list: List[Union[tuple, dict]],
                        user_tag: Optional[str] = None) -> Any:
        """批量执行 SQL，返回影响行数；空参数列表返回 ``None``。"""
        if not args_list:
            return None

        start_time = time.time()
        status = SQLExecutionStatus.SUCCESS

        for attempt in range(2):  # 最多重试1次
            try:
                self._conn.ensure_connection()
                cursor = self._state.connection.cursor()
                try:
                    affected_rows = cursor.executemany(sql, args_list)
                    if not self._state.in_transaction:
                        self._state.connection.commit()

                    # 记录成功的SQL历史
                    self._history.record_result(
                        sql=sql, params=f"批量执行 {len(args_list)} 条记录",
                        start_time=start_time, status=status,
                        affected_rows=affected_rows, user_tag=user_tag)

                    return affected_rows
                finally:
                    cursor.close()
            except pymysql.OperationalError as e:
                if attempt == 0 and self._autoreconnect:
                    self._logger.warning(f"执行批量SQL失败, 尝试重新连接: {e}")
                    self._conn.connect()
                    continue
                if not self._state.in_transaction:
                    self._state.connection.rollback()
                self._logger.error(f"执行批量SQL失败: {sql}")

                # 记录失败的SQL历史
                self._history.record_result(
                    sql=sql, params=f"批量执行 {len(args_list)} 条记录",
                    start_time=start_time, status=SQLExecutionStatus.ERROR,
                    error_message=str(e), user_tag=user_tag)

                raise SQLExecutionError(e) from e
            except Exception as e:
                if not self._state.in_transaction:
                    self._state.connection.rollback()
                self._logger.error(f"执行批量SQL时发生错误: {e}")

                # 记录失败的SQL历史
                self._history.record_result(
                    sql=sql, params=f"批量执行 {len(args_list)} 条记录",
                    start_time=start_time, status=SQLExecutionStatus.ERROR,
                    error_message=str(e), user_tag=user_tag)

                raise SQLExecutionError(e) from e

    def stream_query(self, sql: str, args: Optional[Union[tuple, dict, list]] = None,
                     size: int = 5000, bool_dict: bool = False,
                     use_server_side_cursor: bool = True,
                     use_query_cache: bool = True,
                     user_tag: Optional[str] = None) -> Generator[
            Union[Dict[str, Any], Dict[str, List]], None, None]:
        """流式查询，逐行或逐批 yield 结果。

        Args:
            sql: 查询语句。
            args: 参数。
            size: 每批读取行数。
            bool_dict: ``True`` 时每批 yield 一个列式字典。
            use_server_side_cursor: 是否使用服务器端游标。
            use_query_cache: 仅在该参数为 ``False`` 时注入 ``SQL_NO_CACHE``。
            user_tag: 历史记录标签。
        """
        start_time = time.time()
        total_rows = 0
        status = SQLExecutionStatus.SUCCESS

        self._conn.ensure_connection()
        cursor = None
        try:
            # 仅在显式关闭缓存时注入 SQL_NO_CACHE，默认不改变 SQL 文本
            if not use_query_cache and sql.upper().startswith("SELECT") \
                    and "SQL_NO_CACHE" not in sql.upper():
                sql = sql.replace("SELECT", "SELECT SQL_NO_CACHE", 1)

            # 使用SSCursor实现服务器端游标，显著减少客户端内存占用
            if use_server_side_cursor:
                cursor = self._state.connection.cursor(SSCursor)
            else:
                cursor = self._state.connection.cursor(DictCursor)

            query_start_time = time.time()
            self._logger.debug(f"执行查询: {sql}")
            cursor.execute(sql, args)
            query_time = time.time() - query_start_time
            self._logger.debug(f"SQL执行时间: {query_time:.2f}秒")

            # 针对bool_dict模式的优化
            if bool_dict:
                # 预初始化字段名列表，避免每批数据都重新检查
                field_names = None

                while True:
                    start_fetch = time.time()
                    batch = cursor.fetchmany(size)
                    fetch_time = time.time() - start_fetch
                    if not batch:
                        break

                    total_rows += len(batch)
                    self._logger.debug(f"获取{len(batch)}行数据用时: {fetch_time:.2f}秒")

                    if not field_names and batch:
                        # 第一批时初始化字段名
                        if isinstance(batch[0], dict):
                            field_names = list(batch[0].keys())
                        else:
                            # SSCursor返回元组，需要从游标描述中获取字段名
                            field_names = [desc[0] for desc in cursor.description]

                    # 更高效地构建字典结果
                    start_conv = time.time()
                    result_dict = {field: [] for field in field_names}

                    if isinstance(batch[0], dict):
                        # DictCursor返回的是字典
                        for row in batch:
                            for field in field_names:
                                result_dict[field].append(row[field])
                    else:
                        # SSCursor返回的是元组
                        for row in batch:
                            for i, field in enumerate(field_names):
                                result_dict[field].append(row[i])

                    conv_time = time.time() - start_conv
                    self._logger.debug(f"转换数据格式用时: {conv_time:.2f}秒")

                    yield result_dict
            else:
                # 普通模式逐行返回
                for row in cursor:
                    total_rows += 1
                    if isinstance(row, dict):
                        yield row
                    else:
                        # SSCursor返回元组，转为字典
                        field_names = [desc[0] for desc in cursor.description]
                        yield {field_names[i]: value for i, value in enumerate(row)}

            # 记录成功的SQL历史
            self._history.record_result(
                sql=sql, params=args, start_time=start_time, status=status,
                result_count=total_rows, user_tag=user_tag)

        except Exception as e:
            self._logger.error(f"流式查询失败: {sql} | {e}")

            # 记录失败的SQL历史
            self._history.record_result(
                sql=sql, params=args, start_time=start_time,
                status=SQLExecutionStatus.ERROR, error_message=str(e),
                user_tag=user_tag)

            raise SQLExecutionError(f"流式查询失败: {e}") from e
        finally:
            if cursor:
                cursor.close()


class MySQLMeta:
    """元数据与库/表管理协作类。

    覆盖当前库/表选择、库表列表与结构查询、建库/删库、建表/删表、权限与
    密码修改。查询与执行分别委托给 :class:`MySQLExecutor` 和查询构建器。

    Args:
        adapter: MySQL 适配器（提供 ``config``）。
        pool: 连接池（切换库时清空）。
        builder: SQL 构建器（标识符转义、建表/删表语句）。
        logger: 日志记录器。
        state: 共享运行状态。
        history: 历史记录协作者。
        connection: 连接管理协作者。
        executor: 语句执行协作者。
    """

    def __init__(self, adapter, pool, builder, logger: Optional[Logger],
                 state: MySQLState, history: MySQLHistoryManager,
                 connection: MySQLConnectionManager, executor: MySQLExecutor):
        _ensure_driver()
        self._adapter = adapter
        self._pool = pool
        self._builder = builder
        self._logger = logger
        self._state = state
        self._history = history
        self._conn = connection
        self._executor = executor

    # ------------------ 当前库 / 表 ------------------
    def select_db(self, dbname: str) -> None:
        """切换当前数据库；失败时恢复原库并抛 ``SQLExecutionError``。"""
        # 如果已经是当前数据库，无需切换
        if self._state.selected_db == dbname:
            return

        old_db = self._state.selected_db
        self._state.selected_db = dbname
        self._logger.info(f"切换数据库: {old_db} -> {dbname}")

        try:
            # 如果已经有连接，先执行 USE 命令
            if self._state.connection:
                try:
                    # 尝试直接切换数据库
                    safe_db = self._builder.escape_identifier(dbname)
                    self._executor.execute_sql(f"USE {safe_db}",
                                               user_tag=f"切换数据库到{dbname}")
                    self._logger.debug(f"已通过USE命令切换数据库到 {dbname}")
                    return  # 成功切换，无需重新连接
                except Exception as e:
                    self._logger.warning(f"USE命令失败，将重新连接: {e}")
                    # 如果USE失败，关闭连接并重新建立
                    self._conn.close()

            # 更新连接配置
            self._adapter.config["database"] = dbname

            # 如果连接池存在，关闭所有连接（强制使用新配置）
            if self._pool:
                self._pool.close_all()

            # 重新连接
            self._conn.connect()

            # 记录数据库切换历史（connect() 已记录 mysql 命令行形式的连接记录，
            # 这里补充一条 USE 记录，靠 user_tag 区分用途）
            if self._history.enabled:
                self._history.record(
                    sql=f"USE {self._builder.escape_identifier(dbname)}",
                    params={"from_database": old_db, "to_database": dbname},
                    duration=0.0,
                    status=SQLExecutionStatus.SUCCESS,
                    user_tag=f"切换数据库从{old_db}到{dbname}"
                )

        except Exception as e:
            # 恢复原来的数据库设置
            self._state.selected_db = old_db
            self._logger.error(f"切换数据库失败: {e}")

            # 记录切换失败历史
            if self._history.enabled:
                self._history.record(
                    sql=f"USE {self._builder.escape_identifier(dbname)}",
                    params={"from_database": old_db, "to_database": dbname},
                    duration=0.0,
                    status=SQLExecutionStatus.ERROR,
                    error_message=str(e),
                    user_tag=f"切换数据库失败"
                )
            raise SQLExecutionError(f"无法切换到数据库 {dbname}: {e}") from e

    def select_table(self, tablename: str) -> None:
        """记录当前表，供省略 ``tablename`` 的方法使用。"""
        self._state.selected_table = tablename
        self._logger.debug(f"已记录选择表: {tablename}")

    def get_curdb(self) -> str:
        """返回当前数据库名；未选择时抛 ``RuntimeError``。"""
        if not self._state.selected_db:
            raise RuntimeError("请先选择数据库")
        return self._state.selected_db

    def get_curtable(self) -> str:
        """返回当前表名；未选择时抛 ``RuntimeError``。"""
        if not self._state.selected_table:
            raise RuntimeError("请先选择表")
        return self._state.selected_table

    # ------------------ 元数据查询 ------------------
    def get_curuser(self) -> List[Dict[str, Any]]:
        """返回当前用户信息（``SELECT USER()``）。"""
        return self._executor.query_sql("SELECT USER()", user_tag="获取当前用户")

    def get_version(self) -> List[Dict[str, Any]]:
        """返回数据库版本（``SELECT VERSION()``）。"""
        self._logger.debug("获取数据库版本")
        return self._executor.query_sql("SELECT VERSION()", user_tag="获取数据库版本")

    def get_all_db(self) -> List[str]:
        """返回所有数据库名。"""
        self._logger.debug("获取数据库名")
        result = self._executor.query_sql("SHOW DATABASES", user_tag="获取所有数据库")
        return [row["Database"] for row in result]

    def get_all_nonsys_db(self) -> List[str]:
        """返回除系统库（sys/mysql 等）外的数据库名。"""
        exclude_list = ["sys", "information_schema", "mysql", "performance_schema"]
        self._logger.debug("获取除系统数据库外的所有数据库名")
        all_dbs = self.get_all_db()
        return [db for db in all_dbs if db not in exclude_list]

    def get_tables(self, dbname: str = "") -> List[str]:
        """返回指定库（默认当前库）的表名列表。"""
        dbname = dbname or self._state.selected_db
        if not dbname:
            self._logger.error("未选择数据库, 无法获取表名")
            raise ValueError('未选择数据库, 无法获取表名')

        safe_db = self._builder.escape_identifier(dbname)
        self._logger.debug(f"获取数据库[{dbname}]的所有表")
        result = self._executor.query_sql(f"SHOW TABLES FROM {safe_db}",
                                          user_tag=f"获取数据库{dbname}的表")
        table_column = f"Tables_in_{dbname}"
        return [row[table_column] for row in result]

    def table_exists(self, tablename: str) -> bool:
        """判断表是否存在；未选择数据库时抛 ``ValueError``。"""
        if not self._state.selected_db:
            raise ValueError("未选择数据库")

        tables = self.get_tables()
        return tablename in tables

    def get_columns(self, tablename: str) -> List[str]:
        """返回表的列名列表。"""
        tablename = tablename or self._state.selected_table
        if not tablename:
            raise ValueError("未指定表名")

        result = self._executor.query_sql(
            f"DESCRIBE {self._builder.escape_identifier(tablename)}",
            user_tag=f"获取表{tablename}的列信息")
        return [row["Field"] for row in result]

    def get_table_index(self, tablename: str = '') -> List[Dict[str, Any]]:
        """返回 ``SHOW INDEX`` 的索引信息列表。"""
        tablename = tablename or self._state.selected_table
        if not tablename:
            raise ValueError("未指定表名")

        self._logger.debug(f"获取表[{tablename}]的索引信息")
        return self._executor.query_sql(
            f"SHOW INDEX FROM {self._builder.escape_identifier(tablename)}",
            user_tag=f"获取表{tablename}的索引信息")

    # ------------------ 库 / 表 DDL ------------------
    def create_db(self, dbname: str, bool_autoselect: bool = True) -> None:
        """创建数据库（``IF NOT EXISTS``），可选自动切换过去。"""
        # 注入sql检验 - 严格白名单校验
        if not re.match(r'^[a-zA-Z0-9_$#@]+$', dbname):
            self._logger.error(f"数据库名[{dbname}]不合法, 请使用以下符号: 字母、数字、下划线、美元符号、井号、@")
            raise ValueError(f'数据库名[{dbname}]不合法, 请使用以下符号: 字母、数字、下划线、美元符号、井号、@')

        # 额外安全检查：防止SQL注入关键词
        forbidden_keywords = [';', '--', '/*', '*/', 'DROP', 'DELETE', 'UPDATE', 'INSERT']
        if any(keyword in dbname.upper() for keyword in forbidden_keywords):
            self._logger.error(f"数据库名[{dbname}]包含非法关键词")
            raise ValueError(f'数据库名[{dbname}]包含非法关键词')

        safe_db = self._builder.escape_identifier(dbname)
        self._executor.execute_sql(
            f"CREATE DATABASE IF NOT EXISTS {safe_db} CHARACTER SET utf8 COLLATE utf8_general_ci",
            user_tag=f"创建数据库{dbname}")
        self._logger.info(f"MySQL数据库[{dbname}]创建成功")
        if bool_autoselect:
            self.select_db(dbname)

    def drop_db(self, dbname: str) -> None:
        """删除数据库（``IF EXISTS``）；若删除的是当前库则清除选择。"""
        # 安全校验
        if not re.match(r'^[a-zA-Z0-9_$#@]+$', dbname):
            self._logger.error(f"数据库名[{dbname}]不合法")
            raise ValueError(f'数据库名[{dbname}]不合法')

        safe_db = self._builder.escape_identifier(dbname)
        self._logger.warning(f"即将删除数据库: {dbname}")  # 提升日志级别
        self._executor.execute_sql(f"DROP DATABASE IF EXISTS {safe_db}",
                                   user_tag=f"删除数据库{dbname}")
        self._logger.info(f"MySQL数据库[{dbname}]删除成功")
        if dbname == self._state.selected_db:
            self._state.selected_db = None
            self._logger.debug(f"MySQL数据库[{dbname}]已清除选择")

    def create_table(self, tablename: str, attr_dict: Dict[str, str],
                     primary_key: List[str] = None, bool_id: bool = True,
                     bool_autoselect: bool = True, **kwargs) -> None:
        """创建表。

        Args:
            tablename: 表名（仅允许字母、数字、下划线）。
            attr_dict: ``{列名: MySQL 数据类型}``。
            primary_key: 主键列表；``bool_id=True`` 时会补上 ``id``。
            bool_id: 是否添加/处理自增 ``id`` 列。
            bool_autoselect: 创建后是否 ``select_table``。
            **kwargs: 传给建表构建器的额外参数（engine/charset/indices 等）。
        """
        # 检查表名有效性
        if not re.match(r'^[a-zA-Z0-9_]+$', tablename):
            self._logger.error("表名无效, 只能包含字母、数字和下划线")
            raise ValueError("表名只能包含字母、数字和下划线")

        # 检查attr_dict类型
        if not isinstance(attr_dict, dict):
            self._logger.error("attr_dict必须为字典类型")
            raise TypeError("attr_dict必须为字典类型")

        # 初始化主键列表
        primary_key = primary_key.copy() if primary_key else []

        # 处理自增ID逻辑
        schema = {}
        if bool_id:
            if 'id' in attr_dict:
                # 用户自定义了id列, 验证数据类型并添加AUTO_INCREMENT
                data_type = attr_dict['id'].upper()
                base_type = re.match(r'^\w+', data_type).group()
                allowed_types = ['INT', 'INTEGER', 'TINYINT', 'SMALLINT', 'BIGINT']
                if base_type not in allowed_types:
                    self._logger.error(f"ID列的数据类型{data_type}不支持自增")
                    raise ValueError("ID列必须为整数类型以支持自增")
                if 'AUTO_INCREMENT' not in data_type:
                    data_type += ' AUTO_INCREMENT'
                schema['id'] = data_type
                # 确保ID在主键中
                if 'id' not in primary_key:
                    primary_key.append('id')
                # 添加其他列(排除ID)
                for col, dtype in attr_dict.items():
                    if col != 'id':
                        schema[col] = dtype
            else:
                # 自动添加ID列
                schema['id'] = "INT AUTO_INCREMENT"
                if 'id' not in primary_key:
                    primary_key.append('id')
                # 添加所有列
                schema.update(attr_dict)
        else:
            # 无自增ID, 直接添加所有列
            schema = attr_dict.copy()

        # 生成建表SQL
        sql = self._builder.build_create_table(
            tablename=tablename,
            schema=schema,
            primary_key=primary_key,
            if_not_exists=True,
            **kwargs
        )

        self._logger.debug(f"建表SQL: {sql}")

        # 执行SQL
        self._executor.execute_sql(sql, user_tag=f"创建表{tablename}")
        self._logger.info(f"创建表 {tablename} 成功")
        if bool_autoselect:
            self.select_table(tablename)

    def drop_table(self, tablename: str = '', if_exists: bool = True) -> None:
        """删除表；若删除的是当前表则清除选择。"""
        tablename = tablename or self._state.selected_table
        if not tablename:
            raise ValueError("未指定表名")

        sql = self._builder.build_drop_table(tablename, if_exists)
        self._executor.execute_sql(sql, user_tag=f"删除表{tablename}")
        self._logger.info(f"删除表 {tablename} 成功")
        if tablename == self._state.selected_table:
            self._state.selected_table = None

    # ------------------ 账号 ------------------
    def change_passwd(self, username: str, new_password: str,
                      host: str = "localhost") -> None:
        """修改指定用户的密码（参数化 ``ALTER USER``）。"""
        host = host or "localhost"
        # 参数化查询：用户名和主机作为字符串参数，MySQL会自动添加单引号
        sql = "ALTER USER %s@%s IDENTIFIED BY %s"
        self._executor.execute_sql(sql, (username, host, new_password),
                                   user_tag="修改用户密码")
        self._logger.info("修改密码成功")

    def get_permissions(self) -> Dict[str, List[str]]:
        """返回当前用户的权限 ``{库名: [权限...]}``。"""
        # SQL语句用于查询当前用户的权限
        sql = "SHOW GRANTS FOR CURRENT_USER();"

        result = self._executor.query_sql(sql, user_tag="获取当前用户权限")
        if not result:
            return {}
        # 动态获取列名：取第一行的第一个键（因为 SHOW GRANTS 只有一列）
        # 或者查找以 "Grants for" 开头的键
        grant_key = None
        for key in result[0].keys():
            if key.startswith("Grants for"):
                grant_key = key
                break
        if grant_key is None:
            grant_key = list(result[0].keys())[0]  # fallback
        privileges = [row[grant_key] for row in result]
        self._logger.info("查询当前用户权限成功")
        return _parse_grants(privileges)

    def escape_identifier(self, identifier: str) -> str:
        """转义标识符（反引号）。"""
        return self._builder.escape_identifier(identifier)


class MySQLDataAccess:
    """面向业务的数据操作协作类。

    负责 INSERT / SELECT / UPDATE / DELETE / upsert / 批量插入 / 分页 / 分片 /
    连接查询等；SQL 文本由查询构建器生成，执行交给 :class:`MySQLExecutor`。

    Args:
        builder: SQL 构建器。
        logger: 日志记录器。
        state: 共享运行状态。
        executor: 语句执行协作者。
        connection: 连接管理协作者（批量插入事务、执行计划检查）。
        meta: 元数据协作者（索引提示）。
    """

    def __init__(self, builder, logger: Optional[Logger], state: MySQLState,
                 executor: MySQLExecutor, connection: MySQLConnectionManager,
                 meta: MySQLMeta):
        _ensure_driver()
        self._builder = builder
        self._logger = logger
        self._state = state
        self._executor = executor
        self._conn = connection
        self._meta = meta

    def insert(self, tablename: str = '',
               record: Union[Dict[str, Any], List[Dict[str, Any]]] = None,
               ignore_duplicates: bool = False, return_id: bool = False, **kwargs):
        """插入单条或多条记录。

        Returns:
            ``return_id=True`` 时返回自增 ID，否则返回 ``None``。
        """
        tablename = tablename or self._state.selected_table
        if not tablename:
            raise ValueError("未指定表名")

        if not record:
            self._logger.error("插入数据失败: record 参数不能为空")
            raise ValueError("record 参数不能为空")

        # 构建插入SQL
        sql, params = self._builder.build_insert(
            tablename=tablename,
            data=record,
            ignore=ignore_duplicates,
            **kwargs
        )

        # 执行SQL
        result = self._executor.execute_sql(
            sql, params, user_tag=f"插入数据到表{tablename}", return_last_id=return_id)
        self._logger.info(f"成功插入数据到表 {tablename}")
        return result if return_id else None

    def select(self, tablename: str = "", conditions: Dict = None,
               order: Dict[str, bool] = None, fields: List[str] = None,
               group_by: List[str] = None,
               limit: int = None, offset: int = None, bool_dict: bool = False,
               stream: bool = False, size: int = 5000,
               use_index_hint: bool = False, use_server_side_cursor: bool = True,
               use_query_cache: bool = True,
               user_tag: Optional[str] = None, **kwargs) -> Union[
            list[dict[str, Any]], dict[str, Any], Generator[dict[str, Any], None, None]]:
        """查询数据。

        Returns:
            ``stream=True`` 返回生成器；``bool_dict=True`` 返回列式字典；
            否则返回 ``List[dict]``。
        """
        tablename = tablename or self._state.selected_table
        if not tablename:
            raise ValueError("未指定表名")

        # 构建查询SQL
        sql, params = self._builder.build_select(
            tablename=tablename,
            fields=fields,
            conditions=conditions,
            order=order,
            group_by=group_by,
            limit=limit,
            offset=offset,
            **kwargs
        )

        # 添加索引提示
        if use_index_hint and conditions:
            # 根据条件猜测可能的索引
            index_candidates = []
            for col in conditions:
                if isinstance(col, str):
                    index_candidates.append(col)

            if index_candidates:
                # 检查表是否有这些索引
                safe_table = self._builder.escape_identifier(tablename)
                indexes = self._meta.get_table_index(tablename)
                available_indexes = []

                for index in indexes:
                    if index["Column_name"] in index_candidates:
                        available_indexes.append(index["Key_name"])

                if available_indexes:
                    # 在FROM子句后添加USE INDEX提示
                    sql = sql.replace(f"FROM {safe_table}",
                                      f"FROM {safe_table} USE INDEX ({', '.join(set(available_indexes))})", 1)

        # 流式查询
        if stream:
            return self._executor.stream_query(
                sql=sql,
                args=params,
                size=size,
                bool_dict=bool_dict,
                use_server_side_cursor=use_server_side_cursor,
                use_query_cache=use_query_cache,
                user_tag=user_tag or f"流式查询表{tablename}"
            )

        # 普通查询
        return self._executor.query_sql(sql, params, bool_dict=bool_dict,
                                        user_tag=user_tag or f"查询表{tablename}")

    def update(self, tablename: str = '', update_values: Dict[str, Any] = None,
               conditions: Dict = None, **kwargs):
        """更新数据，返回影响行数。"""
        tablename = tablename or self._state.selected_table
        if not tablename:
            raise ValueError("未指定表名")

        if not update_values:
            raise ValueError("update_values 不能为空")

        # 构建更新SQL
        sql, params = self._builder.build_update(
            tablename=tablename,
            update_values=update_values,
            conditions=conditions,
            **kwargs
        )

        # 执行更新
        affected = self._executor.execute_sql(
            sql, params, user_tag=f"更新表{tablename}", return_affected=True)
        self._logger.info(f"更新表 {tablename} 成功")
        return affected

    def delete(self, tablename: str = '', conditions: Dict = None, **kwargs):
        """删除数据，返回删除行数。"""
        tablename = tablename or self._state.selected_table
        if not tablename:
            raise ValueError("未指定表名")

        # 检查危险操作
        if not conditions:
            self._logger.warning("警告: 正在执行全表删除操作!")

        # 构建删除SQL
        sql, params = self._builder.build_delete(
            tablename=tablename,
            conditions=conditions,
            **kwargs
        )

        # 执行删除
        affected = self._executor.execute_sql(
            sql, params, user_tag=f"删除表{tablename}数据", return_affected=True)
        self._logger.info(f"从表 {tablename} 删除数据成功")
        return affected

    def purge(self, tablename: str = '') -> None:
        """清空表数据（``TRUNCATE``）。"""
        tablename = tablename or self._state.selected_table
        if not tablename:
            raise ValueError("未指定表名")

        # 安全校验
        if not re.match(r'^[a-zA-Z0-9_]+$', tablename):
            self._logger.error(f"表名[{tablename}]不合法")
            raise ValueError(f'表名[{tablename}]不合法')

        safe_table = self._builder.escape_identifier(tablename)
        self._logger.warning(f"即将清空表数据: {tablename}")  # 提升日志级别
        sql = f"TRUNCATE TABLE {safe_table}"
        self._executor.execute_sql(sql, user_tag=f"清空表{tablename}")
        self._logger.info(f"表 {tablename} 已清空")

    def paginate(self, tablename: str = "", conditions: Dict = None,
                 fields: List[str] = None, order: Dict[str, bool] = None,
                 page: int = 1, page_size: int = 100) -> Tuple[List[Dict[str, Any]], int]:
        """分页查询，返回 ``(当前页数据, 总记录数)``。"""
        tablename = tablename or self._state.selected_table
        if not tablename:
            raise ValueError("未指定表名")

        # 计算总记录数
        count_sql, count_params = self._builder.build_select(
            tablename=tablename,
            fields=["COUNT(*) as total"],
            conditions=conditions
        )

        total_result = self._executor.query_one(count_sql, count_params,
                                                user_tag="分页查询-计数")
        total = total_result["total"] if total_result else 0

        # 空结果快速返回
        if total == 0:
            return [], 0

        # 查询分页数据
        offset = (page - 1) * page_size
        data = self.select(
            tablename=tablename,
            conditions=conditions,
            fields=fields,
            order=order,
            limit=page_size,
            offset=offset,
            user_tag=f"分页查询-第{page}页"
        )

        return data, total

    def analyze_query(self, sql: str,
                      args: Optional[Union[tuple, dict, list]] = None) -> Dict[str, Any]:
        """执行 ``EXPLAIN`` 并返回执行计划与简单建议。"""
        self._conn.ensure_connection()

        # 安全检查：确保传入的是SELECT语句
        if not sql.strip().upper().startswith('SELECT'):
            raise ValueError("analyze_query仅支持SELECT语句")

        # 获取执行计划
        explain_sql = f"EXPLAIN {sql}"
        explain_result = self._executor.query_sql(explain_sql, args, user_tag="查询分析")

        # 分析执行计划
        analysis = {
            "execution_plan": explain_result,
            "recommendations": []
        }

        # 检查是否使用索引
        for row in explain_result:
            if row.get("key") is None and row.get("type") not in ["system", "const"]:
                table = row.get("table", "")
                analysis["recommendations"].append(f"表'{table}'未使用索引，考虑为查询条件添加索引")

            if row.get("rows", 0) > 10000:
                analysis["recommendations"].append(f"扫描行数较多({row.get('rows')}行)，考虑优化查询或添加索引")

        return analysis

    def shard_query(self, tablename: str, id_field: str,
                    conditions: Dict = None, fields: List[str] = None,
                    shard_size: int = 10000, process_func: Callable = None):
        """按 ``id_field`` keyset 分片遍历大表。

        Returns:
            有 ``process_func`` 时返回其非空返回值的列表；否则返回全部行。
        """
        tablename = tablename or self._state.selected_table
        if not tablename:
            raise ValueError("未指定表名")

        # 获取最小和最大ID（用于进度展示）
        min_max_sql, min_max_params = self._builder.build_select(
            tablename=tablename,
            fields=[f"MIN({id_field}) as min_id", f"MAX({id_field}) as max_id"],
            conditions=conditions
        )

        result = self._executor.query_one(min_max_sql, min_max_params,
                                          user_tag="分片查询-获取ID范围")
        if not result or result['min_id'] is None:
            return []

        min_id, max_id = result['min_id'], result['max_id']

        # 保证分片数据里带 id_field，才能推进 keyset 游标
        select_fields = list(fields) if fields else None
        if select_fields is not None and id_field not in select_fields:
            select_fields = [id_field] + select_fields

        results = []
        last_id = None

        while True:
            # keyset 分片：id > last_id，避免大偏移量与"按 ID 连续"的假设
            shard_conditions = dict(conditions) if conditions else {}
            if last_id is not None:
                shard_conditions[id_field] = {"$gt": last_id}

            shard_sql, shard_params = self._builder.build_select(
                tablename=tablename,
                fields=select_fields,
                conditions=shard_conditions,
                order={id_field: True},
                limit=shard_size
            )

            self._logger.debug(f"分片查询 {id_field} > {last_id}，上限 {shard_size} 条")
            shard_data = self._executor.query_sql(
                shard_sql, shard_params, user_tag=f"分片查询-{id_field}>{last_id}")

            if not shard_data:
                break

            # 处理分片数据
            if process_func:
                shard_result = process_func(shard_data)
                if shard_result:
                    results.append(shard_result)
            else:
                results.extend(shard_data)

            last_id = shard_data[-1][id_field]

            # 记录进度
            progress = ((last_id - min_id) / (max_id - min_id) * 100
                        if max_id > min_id else 100)
            self._logger.info(f"分片查询进度: {min(progress, 100):.1f}%")

            # 不足一页说明已经取完
            if len(shard_data) < shard_size:
                break

        return results

    def join(self, main_table: str,
             joins: List[Tuple[str, str, JoinType, Dict[str, str]]],
             conditions: Dict = None, fields: Dict[str, List[str]] = None,
             order: Dict[str, bool] = None, limit: int = None, offset: int = None,
             bool_dict: bool = False, **kwargs):
        """执行连接查询并返回结果。"""
        # 构建连接查询SQL
        sql, params = self._builder.build_join(
            main_table=main_table,
            joins=joins,
            fields=fields,
            conditions=conditions,
            order=order,
            limit=limit,
            offset=offset,
            **kwargs
        )

        # 执行查询
        return self._executor.query_sql(sql, params, bool_dict=bool_dict,
                                        user_tag="连接查询")

    def upsert(self, tablename: str, record: Dict[str, Any],
               unique_fields: List[str], **kwargs):
        """``INSERT ... ON DUPLICATE KEY UPDATE``，返回 ``True``。"""
        tablename = tablename or self._state.selected_table
        if not tablename:
            raise ValueError("未指定表名")

        # MySQL支持ON DUPLICATE KEY UPDATE（复用 Builder，避免手工拼 SQL 与重复实现）
        fields = list(record.keys())
        updates = {field: "VALUES(field)" for field in fields if field not in unique_fields}
        sql, params = self._builder.build_insert(
            tablename=tablename,
            data=record,
            on_duplicate=updates if updates else None,
        )

        # 执行SQL
        self._executor.execute_sql(sql, params, user_tag=f"Upsert到表{tablename}")
        self._logger.info(f"Upsert到表 {tablename} 成功")
        return True

    def batch_insert(self, tablename: str, records: List[Dict[str, Any]],
                     size: int = 1000, atomic: bool = True, **kwargs):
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
                # 构建批量插入SQL
                sql, params = self._builder.build_insert(
                    tablename=tablename,
                    data=batch,
                    **kwargs
                )

                # 执行插入
                self._executor.execute_sql(sql, params, user_tag=f"批量插入到表{tablename}")
                total += len(batch)
                self._logger.info(f"批量插入到表 {tablename} 成功，本批插入 {len(batch)} 条")

        if atomic:
            # 所有批次在同一事务中，任一批失败则整体回滚
            with self._conn.transaction():
                _insert_all()
        else:
            _insert_all()

        return total
