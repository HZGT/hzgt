"""SQL 历史记录：记录、查询、统计与导入导出。"""

import json
import pickle
from collections import Counter
from dataclasses import dataclass, asdict, fields
from datetime import datetime
from logging import Logger
from pathlib import Path
from typing import Dict, Optional, Any, List

from ....core.fileop import ensure_dir
from .common import SQLExecutionStatus

# SQL 操作类型前缀表（顺序敏感：短前缀必须排在长前缀之后）
_OPERATION_PREFIXES = (
    ('SELECT', 'SELECT'),
    ('INSERT', 'INSERT'),
    ('UPDATE', 'UPDATE'),
    ('DELETE', 'DELETE'),
    ('CREATE', 'CREATE'),
    ('DROP', 'DROP'),
    ('ALTER', 'ALTER'),
    ('SHOW', 'SHOW'),
    ('DESCRIBE', 'DESCRIBE'),
    ('DESC', 'DESCRIBE'),
    ('EXPLAIN', 'EXPLAIN'),
    ('TRUNCATE', 'TRUNCATE'),
    ('REPLACE', 'REPLACE'),
)


@dataclass
class SQLHistoryRecord:
    """SQL历史记录数据类"""
    id: int  # 记录ID
    sql: str  # SQL语句
    params: Optional[Any]  # 参数
    execution_time: datetime  # 执行时间
    duration: float  # 执行耗时(秒)
    status: SQLExecutionStatus  # 执行状态
    affected_rows: Optional[int]  # 影响行数
    result_count: Optional[int]  # 结果行数
    error_message: Optional[str]  # 错误信息
    database: Optional[str]  # 数据库名
    table: Optional[str]  # 表名
    operation_type: str  # 操作类型 (SELECT, INSERT, UPDATE, DELETE, etc.)
    user_tag: Optional[str]  # 用户标签

    def to_dict(self) -> Dict[str, Any]:
        """转换为字典"""
        data = asdict(self)
        data['execution_time'] = self.execution_time.isoformat()
        data['status'] = self.status.value
        return data

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> 'SQLHistoryRecord':
        """从字典创建实例（忽略字典中多余的未知键）"""
        data = data.copy()
        data['execution_time'] = datetime.fromisoformat(data['execution_time'])
        data['status'] = SQLExecutionStatus(data['status'])
        known_fields = {field.name for field in fields(cls)}
        return cls(**{key: value for key, value in data.items() if key in known_fields})

    def get_sql_preview(self, max_length: int = 100) -> str:
        """获取SQL预览（截断长SQL）"""
        if len(self.sql) <= max_length:
            return self.sql
        return self.sql[:max_length] + "..."

    def is_query_operation(self) -> bool:
        """判断是否为查询操作"""
        return self.operation_type.upper() in ('SELECT', 'SHOW', 'DESCRIBE', 'EXPLAIN')

    def is_modification_operation(self) -> bool:
        """判断是否为修改操作"""
        return self.operation_type.upper() in ('INSERT', 'UPDATE', 'DELETE', 'REPLACE')


class SQLHistory:
    """SQL历史记录管理类"""

    def __init__(self, max_records: int = 100, auto_save: bool = False,
                 save_path: Optional[str] = None, logger: Optional[Logger] = None):
        """
        初始化SQL历史记录管理器

        Args:
            max_records: 最大记录数，超过时自动清理旧记录
            auto_save: 是否自动保存到文件
            save_path: 保存文件路径
            logger: 日志记录器
        """
        self.max_records = max_records
        self.auto_save = auto_save
        self.save_path = save_path
        self.logger = logger
        self._records: List[SQLHistoryRecord] = []
        self._next_id = 1

        # 如果指定了保存路径且文件存在，则加载历史记录
        if self.save_path and Path(self.save_path).exists():
            self.load_from_file()

    def add_record(self, sql: str, params: Optional[Any] = None,
                   duration: float = 0.0, status: SQLExecutionStatus = SQLExecutionStatus.SUCCESS,
                   affected_rows: Optional[int] = None, result_count: Optional[int] = None,
                   error_message: Optional[str] = None, database: Optional[str] = None,
                   table: Optional[str] = None, user_tag: Optional[str] = None) -> SQLHistoryRecord:
        """
        添加历史记录

        Args:
            sql: SQL语句
            params: 参数
            duration: 执行耗时
            status: 执行状态
            affected_rows: 影响行数
            result_count: 结果行数
            error_message: 错误信息
            database: 数据库名
            table: 表名
            user_tag: 用户标签

        Returns:
            创建的历史记录
        """
        # 解析操作类型
        operation_type = self._parse_operation_type(sql)

        record = SQLHistoryRecord(
            id=self._next_id,
            sql=sql.strip(),
            params=params,
            execution_time=datetime.now(),
            duration=duration,
            status=status,
            affected_rows=affected_rows,
            result_count=result_count,
            error_message=error_message,
            database=database,
            table=table,
            operation_type=operation_type,
            user_tag=user_tag
        )

        self._records.append(record)
        self._next_id += 1

        # 检查是否超过最大记录数
        if len(self._records) > self.max_records:
            self._records = self._records[-self.max_records:]

        # 自动保存
        if self.auto_save and self.save_path:
            self.save_to_file()

        if self.logger:
            self.logger.debug(f"添加SQL历史记录: {record.get_sql_preview()}")

        return record

    def _parse_operation_type(self, sql: str) -> str:
        """解析SQL操作类型"""
        sql_upper = sql.strip().upper()
        for prefix, operation_type in _OPERATION_PREFIXES:
            if sql_upper.startswith(prefix):
                return operation_type
        return 'OTHER'

    def get_all_records(self) -> List[SQLHistoryRecord]:
        """获取所有历史记录"""
        return self._records.copy()

    def get_recent_records(self, count: int = 10) -> List[SQLHistoryRecord]:
        """获取最近的N条记录"""
        return self._records[-count:] if count <= len(self._records) else self._records.copy()

    def get_records_by_time_range(self, start_time: datetime,
                                  end_time: Optional[datetime] = None) -> List[SQLHistoryRecord]:
        """
        按时间范围获取记录

        Args:
            start_time: 开始时间
            end_time: 结束时间，默认为当前时间

        Returns:
            符合条件的记录列表
        """
        if end_time is None:
            end_time = datetime.now()

        return [record for record in self._records
                if start_time <= record.execution_time <= end_time]

    def get_records_by_operation(self, operation_type: str) -> List[SQLHistoryRecord]:
        """按操作类型获取记录"""
        operation_type = operation_type.upper()
        return [record for record in self._records
                if record.operation_type.upper() == operation_type]

    def get_records_by_status(self, status: SQLExecutionStatus) -> List[SQLHistoryRecord]:
        """按执行状态获取记录"""
        return [record for record in self._records if record.status == status]

    def get_records_by_database(self, database: str) -> List[SQLHistoryRecord]:
        """按数据库获取记录"""
        return [record for record in self._records
                if record.database == database]

    def get_records_by_table(self, table: str) -> List[SQLHistoryRecord]:
        """按表名获取记录"""
        return [record for record in self._records
                if record.table == table]

    def search_records(self, keyword: str, case_sensitive: bool = False) -> List[SQLHistoryRecord]:
        """
        搜索包含关键词的记录

        Args:
            keyword: 搜索关键词
            case_sensitive: 是否区分大小写

        Returns:
            匹配的记录列表
        """
        if not case_sensitive:
            keyword = keyword.lower()

        results = []
        for record in self._records:
            search_text = record.sql if case_sensitive else record.sql.lower()
            if keyword in search_text:
                results.append(record)

        return results

    def get_statistics(self) -> Dict[str, Any]:
        """获取历史记录统计信息"""
        if not self._records:
            return {
                'total_records': 0,
                'operation_stats': {},
                'status_stats': {},
                'avg_duration': 0,
                'total_duration': 0,
                'date_range': None
            }

        # 操作类型 / 状态 / 耗时统计
        operation_stats = dict(Counter(record.operation_type for record in self._records))
        status_stats = dict(Counter(record.status.value for record in self._records))
        total_duration = sum(record.duration for record in self._records)

        # 时间范围
        earliest = min(record.execution_time for record in self._records)
        latest = max(record.execution_time for record in self._records)

        return {
            'total_records': len(self._records),
            'operation_stats': operation_stats,
            'status_stats': status_stats,
            'avg_duration': total_duration / len(self._records),
            'total_duration': total_duration,
            'date_range': {
                'earliest': earliest.isoformat(),
                'latest': latest.isoformat()
            }
        }

    def get_slow_queries(self, threshold: float = 1.0) -> List[SQLHistoryRecord]:
        """
        获取慢查询记录

        Args:
            threshold: 慢查询阈值(秒)

        Returns:
            慢查询记录列表
        """
        return [record for record in self._records
                if record.duration >= threshold]

    def get_failed_queries(self) -> List[SQLHistoryRecord]:
        """获取失败的查询记录"""
        return self.get_records_by_status(SQLExecutionStatus.ERROR)

    def clear_records(self, keep_recent: int = 0):
        """
        清空历史记录

        Args:
            keep_recent: 保留最近N条记录
        """
        if keep_recent > 0:
            self._records = self._records[-keep_recent:]
        else:
            self._records.clear()

        if self.logger:
            self.logger.info(f"清空SQL历史记录，保留最近{keep_recent}条")

    def export_to_dict(self) -> List[Dict[str, Any]]:
        """导出为字典列表"""
        return [record.to_dict() for record in self._records]

    def import_from_dict(self, data: List[Dict[str, Any]]):
        """从字典列表导入"""
        self._records = [SQLHistoryRecord.from_dict(item) for item in data]
        if self._records:
            self._next_id = max(record.id for record in self._records) + 1
        else:
            self._next_id = 1

    def save_to_file(self, file_path: Optional[str] = None):
        """
        保存历史记录到文件

        Args:
            file_path: 文件路径，默认使用初始化时的路径
        """
        file_path = file_path or self.save_path
        if not file_path:
            raise ValueError("未指定保存文件路径")

        try:
            path = Path(file_path)
            ensure_dir(path.parent)

            # 根据文件扩展名选择保存格式
            if path.suffix.lower() == '.json':
                with open(file_path, 'w', encoding='utf-8') as f:
                    json.dump(self.export_to_dict(), f, ensure_ascii=False, indent=2)
            else:
                # 默认使用pickle格式
                with open(file_path, 'wb') as f:
                    pickle.dump(self._records, f)

            if self.logger:
                self.logger.debug(f"SQL历史记录已保存到: {file_path}")
        except Exception as e:
            if self.logger:
                self.logger.error(f"保存SQL历史记录失败: {e}")
            raise

    def load_from_file(self, file_path: Optional[str] = None):
        """
        从文件加载历史记录

        Args:
            file_path: 文件路径，默认使用初始化时的路径
        """
        file_path = file_path or self.save_path
        if not file_path or not Path(file_path).exists():
            return

        try:
            path = Path(file_path)

            # 根据文件扩展名选择加载格式
            if path.suffix.lower() == '.json':
                with open(file_path, 'r', encoding='utf-8') as f:
                    data = json.load(f)
                    self.import_from_dict(data)
            else:
                # 默认使用pickle格式
                with open(file_path, 'rb') as f:
                    self._records = pickle.load(f)
                    if self._records:
                        self._next_id = max(record.id for record in self._records) + 1

            if self.logger:
                self.logger.debug(f"从文件加载SQL历史记录: {file_path}, 共{len(self._records)}条")
        except Exception as e:
            if self.logger:
                self.logger.error(f"加载SQL历史记录失败: {e}")
            # 加载失败时不抛出异常，继续使用空的历史记录


class SQLHistoryManager:
    """SQL 历史记录协作类（MySQL / SQLite / PostgreSQL 共用）。

    在 :class:`SQLHistory` 之上补充两点：按当前库/表自动补全上下文，
    以及统一的「未启用」判断。``enable_history`` 通过 ``enabled``
    回调实时读取，保持各 op 类 ``enable_history`` 可被外部修改的行为。

    三个方言原先各有一份几乎相同的实现，这里收敛为一份；各方言模块用
    子类别名保留原有类名。

    Args:
        state: 共享状态，需提供 ``selected_db`` / ``selected_table`` 属性。
        enabled: 返回是否启用历史记录的可调用对象。
        max_records: 历史记录最大条数。
        auto_save: 是否自动落盘。
        save_path: 自动落盘路径。
        logger: 日志记录器。
    """

    def __init__(self, state: Any, enabled, max_records: int = 100,
                 auto_save: bool = False, save_path: Optional[str] = None,
                 logger: Optional[Logger] = None):
        self._state = state
        self._enabled = enabled
        self._logger = logger
        # 构造时决定是否需要历史存储；之后即使 enable_history 被改成 True，
        # 也不会凭空创建存储（与旧实现的 __history 为 None 行为一致）。
        self._store: Optional[SQLHistory] = (
            SQLHistory(max_records=max_records, auto_save=auto_save,
                       save_path=save_path, logger=logger)
            if enabled() else None
        )

    @property
    def enabled(self) -> bool:
        """历史记录当前是否真正可用（开关打开且存储对象存在）。"""
        return bool(self._enabled()) and self._store is not None

    @property
    def store(self) -> Optional[SQLHistory]:
        """底层 :class:`SQLHistory` 实例，未启用时为 ``None``。"""
        return self._store

    def record(self, sql: str, params: Optional[Any] = None,
               duration: float = 0.0,
               status: SQLExecutionStatus = SQLExecutionStatus.SUCCESS,
               affected_rows: Optional[int] = None,
               result_count: Optional[int] = None,
               error_message: Optional[str] = None,
               user_tag: Optional[str] = None) -> Optional[SQLHistoryRecord]:
        """写入一条历史记录，自动补全当前库/表；未启用时返回 ``None``。"""
        if not self.enabled:
            return None
        return self._store.add_record(
            sql=sql,
            params=params,
            duration=duration,
            status=status,
            affected_rows=affected_rows,
            result_count=result_count,
            error_message=error_message,
            database=self._state.selected_db,
            table=self._state.selected_table,
            user_tag=user_tag,
        )

    def record_result(self, sql: str, params: Optional[Any], start_time: float,
                      status: SQLExecutionStatus, *,
                      affected_rows: Optional[int] = None,
                      result_count: Optional[int] = None,
                      error_message: Optional[str] = None,
                      user_tag: Optional[str] = None) -> Optional[SQLHistoryRecord]:
        """按「开始时间」计算耗时后写入一条执行结果记录。"""
        import time

        return self.record(
            sql=sql,
            params=params,
            duration=time.time() - start_time,
            status=status,
            affected_rows=affected_rows,
            result_count=result_count,
            error_message=error_message,
            user_tag=user_tag,
        )

    def get_all_records(self) -> List[SQLHistoryRecord]:
        """返回全部历史记录；未启用时返回空列表。"""
        return self._store.get_all_records() if self._store else []

    def get_statistics(self) -> Dict[str, Any]:
        """返回统计信息；未启用时返回全零结构。"""
        if self._store is None:
            return {
                'total_records': 0,
                'operation_stats': {},
                'status_stats': {},
                'avg_duration': 0,
                'total_duration': 0,
                'date_range': None,
            }
        return self._store.get_statistics()

    def clear_records(self, keep_recent: int = 0) -> None:
        """清空历史记录，可保留最近 N 条。"""
        if self._store:
            self._store.clear_records(keep_recent)

    def save_to_file(self, file_path: str) -> None:
        """导出历史记录；未启用时抛 ``RuntimeError``。"""
        if not self.enabled:
            raise RuntimeError("SQL历史记录功能未启用")
        self._store.save_to_file(file_path)

    def load_from_file(self, file_path: str) -> None:
        """导入历史记录；未启用时抛 ``RuntimeError``。"""
        if not self.enabled:
            raise RuntimeError("SQL历史记录功能未启用")
        self._store.load_from_file(file_path)

    def enable_auto_save(self, save_path: str) -> None:
        """打开自动落盘并设置路径；未启用时抛 ``RuntimeError``。"""
        if not self.enabled:
            raise RuntimeError("SQL历史记录功能未启用")
        self._store.auto_save = True
        self._store.save_path = save_path

    def disable_auto_save(self) -> None:
        """关闭自动落盘；未启用时静默返回。"""
        if self.enabled:
            self._store.auto_save = False


def print_history_summary(manager: SQLHistoryManager, count: int = 10) -> None:
    """打印历史记录摘要（三个方言原先各有一份相同实现）。"""
    if not manager.enabled:
        print("SQL历史记录功能未启用")
        return

    all_history = [record.to_dict() for record in manager.get_all_records()]
    stats = manager.get_statistics()
    if not all_history:
        print("\n=== SQL历史记录摘要 ===")
        print("没有历史记录可显示")
        print("=" * 30)
        return

    all_history.sort(key=lambda x: x['execution_time'], reverse=True)
    recent_records = all_history[:count]

    print("\n=== SQL历史记录摘要 ===")
    print(f"总记录数: {stats['total_records']}")
    print(f"平均执行时间: {stats['avg_duration']:.3f}秒")
    print(f"总执行时间: {stats['total_duration']:.3f}秒")

    if stats['operation_stats']:
        print("\n操作类型统计:")
        for op_type, op_count in stats['operation_stats'].items():
            print(f"  {op_type}: {op_count}次")

    if stats['status_stats']:
        print("\n执行状态统计:")
        for status, status_count in stats['status_stats'].items():
            print(f"  {status}: {status_count}次")

    print(f"\n最近{len(recent_records)}条记录:")
    for i, record in enumerate(recent_records, 1):
        exec_time = datetime.fromisoformat(record['execution_time'])
        status_icon = "✓" if record['status'] == "success" else "✗"
        sql_preview = record['sql']
        if len(sql_preview) > 100:
            sql_preview = sql_preview[:97] + "..."
        print(f"  {i}. [{exec_time.strftime('%H:%M:%S')}] {status_icon} "
              f"{record['operation_type']} - {sql_preview} "
              f"({record['duration']:.3f}s)")

    print("=" * 30)
