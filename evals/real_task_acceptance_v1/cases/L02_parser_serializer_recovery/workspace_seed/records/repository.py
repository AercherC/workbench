from __future__ import annotations

from collections.abc import Iterable

from .model import Record
from .parser import parse_line
from .serializer import serialize_line


# 从多行文本加载记录并忽略空行。
def load_text(text: str) -> list[Record]:
    return [parse_line(line) for line in text.splitlines() if line.strip()]


# 按输入顺序导出多条记录。
def dump_text(records: Iterable[Record]) -> str:
    return "\n".join(serialize_line(record) for record in records)
