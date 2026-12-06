# -*- coding: utf-8 -*-
"""三种方言共用的 WHERE 条件构建。

原先 MySQL / SQLite / PostgreSQL 各有一份几乎相同的 ``_build_where_clause``，
差异只在标识符转义函数和占位符。这里抽成一份，方言构建器只传：

- ``escape``：标识符转义函数（MySQL 支持表达式，SQLite/PG 为双引号）；
- ``placeholder``：``%s`` 或 ``?``。

空 ``IN`` / ``NOT IN`` 统一生成 ``1=0`` / ``1=1``，避免 SQLite/PG 生成非法的
``IN ()``（这是本次收敛顺带修掉的边界问题）。
"""

from typing import Any, Dict, List, Optional, Tuple

from .constants import AVAILABLE_OPERATORS_UPPER


def build_operator_clause(column: str, operator: str, value: Any,
                          placeholder: str = "%s") -> Tuple[str, List]:
    """构建单个操作符子句与参数。

    Args:
        column: 已转义的列名。
        operator: 规范化后的 SQL 操作符（如 ``>``、``IN``、``IS NOT``）。
        value: 条件值。
        placeholder: 参数占位符。

    Returns:
        ``(子句, 参数列表)``。

    Raises:
        ValueError: ``BETWEEN`` 值不是二元组，或 ``IN`` 值不是列表/元组。
    """
    params: List[Any] = []

    if operator in ("BETWEEN", "NOT BETWEEN"):
        if not isinstance(value, (list, tuple)) or len(value) != 2:
            raise ValueError(f"{operator} 需要两个值的列表")
        return f"{column} {operator} {placeholder} AND {placeholder}", list(value)

    if operator in ("IN", "NOT IN"):
        if not isinstance(value, (list, tuple)):
            raise ValueError(f"{operator} 需要列表或元组")
        if not value:
            # 空集合：IN 恒假、NOT IN 恒真
            return ("1=0" if operator == "IN" else "1=1"), []
        placeholders = ", ".join([placeholder] * len(value))
        return f"{column} {operator} ({placeholders})", list(value)

    if operator in ("IS", "IS NOT"):
        if value is None:
            return f"{column} {operator} NULL", []
        return f"{column} {operator} {placeholder}", [value]

    return f"{column} {operator} {placeholder}", [value]


def build_where_clause(conditions: Optional[Dict],
                       escape,
                       placeholder: str = "%s",
                       operators: Optional[Dict[str, str]] = None) -> Tuple[str, List]:
    """构建 WHERE 子句与参数列表（支持 ``$or`` / ``$and`` 嵌套）。

    Args:
        conditions: 条件字典。
        escape: 标识符转义函数。
        placeholder: 参数占位符。
        operators: 操作符映射，默认 ``AVAILABLE_OPERATORS_UPPER``。

    Returns:
        ``(where_clause, params)``；无条件时返回 ``("", [])``。
    """
    if not conditions:
        return "", []

    operator_map = operators or AVAILABLE_OPERATORS_UPPER
    where_parts: List[str] = []
    params: List[Any] = []

    if "$or" in conditions or "$and" in conditions:
        for key, joiner in (("$or", " OR "), ("$and", " AND ")):
            if key not in conditions:
                continue
            subclauses = []
            for subcond in conditions[key]:
                subwhere, subparams = build_where_clause(
                    subcond, escape, placeholder, operator_map)
                if subwhere:
                    subclauses.append(f"({subwhere})")
                    params.extend(subparams)
            if subclauses:
                where_parts.append(f"({joiner.join(subclauses)})")

        other_conditions = {k: v for k, v in conditions.items()
                            if k not in ("$or", "$and")}
        if other_conditions:
            subwhere, subparams = build_where_clause(
                other_conditions, escape, placeholder, operator_map)
            if subwhere:
                where_parts.append(subwhere)
                params.extend(subparams)
    else:
        for column, value in conditions.items():
            if column.startswith("$"):
                continue

            safe_col = escape(column.strip())

            if isinstance(value, dict):
                for op_symbol, op_value in value.items():
                    op = operator_map.get(op_symbol.upper())
                    if not op:
                        raise ValueError(f"无效操作符: {op_symbol}")
                    clause, clause_params = build_operator_clause(
                        safe_col, op, op_value, placeholder)
                    where_parts.append(clause)
                    params.extend(clause_params)
            elif value is None:
                where_parts.append(f"{safe_col} IS NULL")
            else:
                where_parts.append(f"{safe_col} = {placeholder}")
                params.append(value)

    return (" AND ".join(where_parts), params) if where_parts else ("", [])
