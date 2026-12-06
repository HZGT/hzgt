# -*- coding: utf-8 -*-
"""SQL 操作基类：连接/事务抽象、WHERE 构建与通用执行协议。"""

from abc import ABC, abstractmethod
from contextlib import contextmanager
from logging import Logger
from typing import Dict, Optional, Any, List, Tuple, Union

from .common import JoinType
from .conditions import build_where_clause
from .constants import AVAILABLE_OPERATORS, AVAILABLE_OPERATORS_UPPER


class SQLutilop(ABC):
    """
    SQL操作工具抽象基类

    设计为可扩展到多种数据库的通用SQL接口，子类需要实现特定数据库的具体逻辑
    """

    def __init__(self, logger: Optional[Logger] = None):
        """
        初始化SQL工具基类

        Args:
            logger: 日志记录器，如果为None则创建默认的记录器
        """
        # 日志配置
        self.logger = logger or self._create_default_logger()
        self._connection = None
        self._cursor = None
        self._transaction_level = 0

    @abstractmethod
    def _create_default_logger(self) -> Logger:
        """
        创建默认日志记录器

        Returns:
            Logger: 日志记录器实例
        """
        pass

    def __enter__(self):
        """上下文管理器入口"""
        self.connect()
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        """上下文管理器出口"""
        if exc_type is not None:
            self.logger.error(f"发生异常: {exc_val}")
            self.rollback()
        else:
            self.commit()
        self.close()
        return False  # 允许异常向上传播

    # @abstractmethod
    def connect(self):
        """建立数据库连接"""
        pass

    # @abstractmethod
    def close(self):
        """关闭数据库连接"""
        pass

    # @abstractmethod
    def commit(self):
        """提交事务"""
        pass

    # @abstractmethod
    def rollback(self):
        """回滚事务"""
        pass

    @contextmanager
    def transaction(self):
        """
        事务上下文管理器

        用法:
        with db.transaction():
            db.execute(sql1)
            db.execute(sql2)
        """
        self._begin_transaction()
        try:
            yield
            self._end_transaction(commit=True)
        except Exception as e:
            self._end_transaction(commit=False)
            raise e

    # @abstractmethod
    def _begin_transaction(self):
        """开始事务（具体实现由子类提供）"""
        pass

    # @abstractmethod
    def _end_transaction(self, commit: bool = True):
        """
        结束事务

        Args:
            commit: 是否提交事务，False表示回滚
        """
        pass

    @abstractmethod
    def create_table(self,
                     tablename: str,
                     schema: Union[Dict[str, str], Dict[str, Dict]],
                     primary_key: Optional[List[str]] = None,
                     if_not_exists: bool = True,
                     **kwargs) -> bool:
        """
        创建表

        Args:
            tablename: 表名
            schema: 表结构，可以是{列名:类型}或{列名:{type:类型,constraint:约束}}
            primary_key: 主键列表
            if_not_exists: 是否添加IF NOT EXISTS子句
            **kwargs: 额外参数，如索引定义等

        Returns:
            是否成功创建表
        """
        pass

    @abstractmethod
    def insert(self,
               tablename: str,
               record: Union[Dict[str, Any], List[Dict[str, Any]]],
               return_id: bool = False,
               **kwargs) -> Union[int, List[int], None]:
        """
        插入数据

        Args:
            tablename: 表名
            record: 要插入的记录或记录列表
            return_id: 是否返回插入的ID
            **kwargs: 数据库特定选项

        Returns:
            如果return_id为True，返回插入的ID或ID列表；否则返回None
        """
        pass

    @abstractmethod
    def select(self,
               tablename: str,
               conditions: Optional[Dict] = None,
               order: Optional[Dict[str, bool]] = None,  # True升序，False降序
               fields: Optional[List[str]] = None,
               limit: Optional[int] = None,
               offset: Optional[int] = None,
               group_by: Optional[List[str]] = None,
               having: Optional[Dict] = None,
               **kwargs) -> List[Dict[str, Any]]:
        """
        查询数据

        Args:
            tablename: 表名
            conditions: 查询条件
            order: 排序条件，{列名:是否升序}
            fields: 要获取的字段列表
            limit: 限制返回记录数
            offset: 跳过前N条记录
            group_by: 分组字段
            having: 分组筛选条件
            **kwargs: 数据库特定选项

        Returns:
            查询结果列表
        """
        pass

    @abstractmethod
    def update(self,
               tablename: str,
               update_values: Dict[str, Any],
               conditions: Optional[Dict] = None,
               **kwargs) -> int:
        """
        更新数据

        Args:
            tablename: 表名
            update_values: 要更新的值
            conditions: 更新条件
            **kwargs: 数据库特定选项

        Returns:
            更新的记录数
        """
        pass

    @abstractmethod
    def delete(self,
               tablename: str,
               conditions: Optional[Dict] = None,
               **kwargs) -> int:
        """
        删除数据

        Args:
            tablename: 表名
            conditions: 删除条件
            **kwargs: 数据库特定选项

        Returns:
            删除的记录数
        """
        pass

    @abstractmethod
    def drop_table(self,
                   tablename: str,
                   if_exists: bool = True) -> bool:
        """
        删除表

        Args:
            tablename: 表名
            if_exists: 是否添加IF EXISTS子句

        Returns:
            是否成功删除表
        """
        pass

    @abstractmethod
    def table_exists(self, tablename: str) -> bool:
        """
        检查表是否存在

        Args:
            tablename: 表名

        Returns:
            表是否存在
        """
        pass

    @abstractmethod
    def get_columns(self, tablename: str) -> List[str]:
        """
        获取表的列名列表

        Args:
            tablename: 表名

        Returns:
            列名列表
        """
        pass

    @abstractmethod
    def join(self,
             main_table: str,
             joins: List[Tuple[str, str, JoinType, Dict[str, str]]],
             conditions: Optional[Dict] = None,
             fields: Optional[Dict[str, List[str]]] = None,
             order: Optional[Dict[str, bool]] = None,
             limit: Optional[int] = None,
             offset: Optional[int] = None,
             **kwargs) -> List[Dict[str, Any]]:
        """
        执行连接查询

        Args:
            main_table: 主表名
            joins: 连接定义列表，每项为(表名, 别名, 连接类型, {主表字段:连接表字段})
            conditions: 查询条件
            fields: 要获取的字段，格式为{表名或别名:[字段列表]}
            order: 排序条件，{列名:是否升序}
            limit: 限制返回记录数
            offset: 跳过前N条记录
            **kwargs: 数据库特定选项

        Returns:
            查询结果列表
        """
        pass

    def batch_insert(self,
                     tablename: str,
                     records: List[Dict[str, Any]],
                     batch_size: int = 1000,
                     **kwargs) -> int:
        """
        批量插入数据，自动分批

        Args:
            tablename: 表名
            records: 记录列表
            batch_size: 每批记录数
            **kwargs: 传递给insert方法的额外参数

        Returns:
            插入记录总数
        """
        total = 0
        for i in range(0, len(records), batch_size):
            batch = records[i:i + batch_size]
            self.insert(tablename, batch, **kwargs)
            total += len(batch)
        return total

    def upsert(self,
               tablename: str,
               record: Dict[str, Any],
               unique_fields: List[str],
               **kwargs) -> bool:
        """
        更新插入操作(若存在则更新，不存在则插入)
        默认实现，子类可能有更高效的原生实现

        Args:
            tablename: 表名
            record: 记录
            unique_fields: 唯一标识字段列表
            **kwargs: 数据库特定选项

        Returns:
            操作是否成功
        """
        # 构建查询条件
        conditions = {field: record[field] for field in unique_fields if field in record}
        if not conditions:
            raise ValueError("必须提供至少一个唯一字段进行upsert操作")

        # 查询记录是否存在
        exists = self.select(tablename, conditions, limit=1)

        if exists:
            # 更新现有记录
            update_values = {k: v for k, v in record.items() if k not in unique_fields}
            if update_values:
                return self.update(tablename, update_values, conditions, **kwargs) > 0
            return True
        else:
            # 插入新记录
            return self.insert(tablename, record, **kwargs) is not None

    @staticmethod
    def _escape_identifier(identifier: str) -> str:
        """
        转义标识符(表名、列名)，防止SQL注入和关键字冲突

        Args:
            identifier: 需要转义的标识符

        Returns:
            转义后的标识符
        """
        # 具体实现因数据库而异，这是通用模式
        return '`' + identifier.replace('`', '``') + '`'

    def _build_where_clause(self,
                            conditions: Dict,
                            param_style: str = '%s') -> Tuple[str, List]:
        """构建 WHERE 子句（复用 sqlcore.conditions 的共享实现）。

        子类仍可覆盖；此方法保留以兼容旧的基类调用方式。
        """
        return build_where_clause(conditions, self._escape_identifier,
                                  param_style, AVAILABLE_OPERATORS_UPPER)
