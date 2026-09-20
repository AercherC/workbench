from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Record:
    record_id: str
    owner: str
    amount: int
    note: str

    # 校验字段并创建不可变记录，避免坏数据进入后续调用方。
    @classmethod
    def from_fields(cls, fields: list[str]) -> "Record":
        if len(fields) != 4:
            raise ValueError("record must have four fields")
        record_id, owner, raw_amount, note = fields
        if not record_id.strip() or not owner.strip():
            raise ValueError("record id and owner must not be empty")
        try:
            amount = int(raw_amount)
        except ValueError as exc:
            raise ValueError("amount must be an integer") from exc
        if amount < 0:
            raise ValueError("amount must be non-negative")
        return cls(record_id, owner, amount, note)
