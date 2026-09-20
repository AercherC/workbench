from __future__ import annotations

from collections.abc import Iterable

from .model import Record
from .parser import parse_line
from .serializer import serialize_line


# 从多行文本加载记录，保留顺序并忽略纯空行。
def load_text(text: str) -> list[Record]:
    records: list[Record] = []
    for line in text.splitlines():
        if line.strip():
            records.append(parse_line(line))
    return records


# 按输入顺序导出多条记录并保持行边界。
def dump_text(records: Iterable[Record]) -> str:
    return "\n".join(serialize_line(record) for record in records)
