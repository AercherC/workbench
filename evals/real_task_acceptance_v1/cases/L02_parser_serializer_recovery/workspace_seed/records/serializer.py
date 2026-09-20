from __future__ import annotations

from .model import Record


# 将记录写成旧式的 pipe-separated 文本。
def serialize_line(record: Record) -> str:
    return f"{record.record_id}|{record.owner}|{record.amount}|{record.note}"
