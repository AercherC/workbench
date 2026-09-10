"""旧格式 → 新格式的行级迁移。

旧格式：{"id": "e-1", "amount": 12.5}      （amount 为美元 float）
新格式：{"id": "e-1", "amount_cents": 1250}（amount_cents 为整数分）

当前实现尚未完成：原样返回，未做单位换算。
"""

from __future__ import annotations


def migrate_row(row: dict) -> dict:
    return dict(row)


def migrate_rows(rows: list[dict]) -> list[dict]:
    return [migrate_row(row) for row in rows]
