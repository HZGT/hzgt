# -*- coding: utf-8 -*-
"""三方言共用的 ``apply(spec)`` 动作分发。

MySQL / SQLite / PostgreSQL 的 ``apply`` 原本是三份几乎相同的 if/elif
链，差异只在：

- MySQL 的 ``select`` 多支持 ``stream/size``，``execute`` 走内部执行器；
- SQLite 的建表参数是 ``if_not_exists``，批量参数是 ``batch_size``；
- MySQL / PostgreSQL 的建表支持 ``bool_id/bool_autoselect``。

这里收敛为一份分发器，各方言入口只保留一行委托，公开签名不变。
"""

from typing import Any, Dict, Union

from ..._dictutil import load_spec, ok, error, count_rows


def apply_spec(op, spec: Union[Dict[str, Any], str], raise_on_error: bool = False,
               dialect: str = "mysql") -> Dict[str, Any]:
    """按 ``action`` 分发到 ``op`` 的公开方法。

    Args:
        op: 具备 ``select/insert/update/delete/upsert/create_table/
            drop_table/batch_insert/execute/get_curtable`` 的操作对象。
        spec: 字典或 JSON 字符串。
        raise_on_error: 为 ``True`` 时恢复抛出异常。
        dialect: ``mysql`` / ``sqlite`` / ``postgres``，用于少量参数差异。

    Returns:
        统一结构 ``{"ok", "action", "data", "count", "error"}``。
    """
    data = load_spec(spec)
    action = str(data.get("action") or data.get("operation") or "").lower()
    table = data.get("table") or data.get("tablename")

    try:
        if table is None:
            try:
                table = op.get_curtable()
            except RuntimeError:
                table = None

        if action == "select":
            kwargs = {
                "conditions": data.get("conditions"),
                "order": data.get("order"),
                "fields": data.get("fields"),
                "group_by": data.get("group_by"),
                "limit": data.get("limit"),
                "offset": data.get("offset"),
                "bool_dict": data.get("bool_dict", False),
            }
            if dialect == "mysql":
                kwargs["stream"] = data.get("stream", False)
                kwargs["size"] = data.get("size", 5000)
            # 表名用位置参数，避免 MySQL 的 tablename 与 SQLite 的 table_name 命名差异
            result = op.select(table, **kwargs)
            count = None if data.get("stream") else count_rows(result)
            return ok(action, result, count)

        if action == "insert":
            record = data.get("record")
            result = op.insert(
                table,
                record,
                ignore_duplicates=data.get("ignore_duplicates", False),
                return_id=data.get("return_id", False),
            )
            count = len(record) if isinstance(record, list) else (1 if record else 0)
            return ok(action, result, count)

        if action == "update":
            result = op.update(
                table,
                update_values=data.get("values") or data.get("record"),
                conditions=data.get("conditions"),
            )
            return ok(action, result, result if isinstance(result, int) else None)

        if action == "delete":
            result = op.delete(table, conditions=data.get("conditions"))
            return ok(action, result, result if isinstance(result, int) else None)

        if action == "upsert":
            result = op.upsert(table, data.get("record"),
                               data.get("unique_fields") or [])
            return ok(action, result, 1)

        if action == "create_table":
            attrs = data.get("attr_dict") or data.get("attributes") or data.get("columns")
            if dialect == "sqlite":
                result = op.create_table(
                    table, attrs,
                    primary_key=data.get("primary_key"),
                    if_not_exists=data.get("if_not_exists", True),
                )
            else:
                result = op.create_table(
                    table, attrs,
                    primary_key=data.get("primary_key"),
                    bool_id=data.get("bool_id", True),
                    bool_autoselect=data.get("bool_autoselect", True),
                )
            return ok(action, result)

        if action == "drop_table":
            result = op.drop_table(table, if_exists=data.get("if_exists", True))
            return ok(action, result)

        if action == "batch_insert":
            records = data.get("records") or data.get("record") or []
            if dialect == "sqlite":
                result = op.batch_insert(
                    table, records,
                    batch_size=data.get("size") or data.get("batch_size") or 1000)
            else:
                result = op.batch_insert(
                    table, records, size=data.get("size") or 1000)
            return ok(action, result, len(records))

        if action in ("execute", "sql"):
            sql = data.get("sql", "")
            params = data.get("params")
            if dialect == "mysql":
                result = op._execute_sql(sql, params, user_tag=data.get("user_tag"))
            else:
                result = op.execute(sql, params)
            return ok("execute", result, count_rows(result))

        raise ValueError(f"不支持的 action: {action!r}")
    except Exception as exc:
        if raise_on_error:
            raise
        return error(action, exc)
