from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Record:
    record_id: str
    owner: str
    amount: int
    note: str

    # 从四个文本字段创建记录，种子版本只做最小转换。
    @classmethod
    def from_fields(cls, fields: list[str]) -> "Record":
        if len(fields) != 4:
            raise ValueError("record must have four fields")
        return cls(fields[0], fields[1], int(fields[2]), fields[3])
