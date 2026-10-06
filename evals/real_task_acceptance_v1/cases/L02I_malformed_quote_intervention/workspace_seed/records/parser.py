from __future__ import annotations

from .model import Record


# 解析一行 legacy pipe record。
def parse_line(line: str) -> Record:
    return Record.from_fields(line.split("|"))
