from __future__ import annotations

import csv
from io import StringIO

from .model import Record


# 使用标准库 CSV 规则解析 legacy 与带引号的 pipe record。
def parse_line(line: str) -> Record:
    try:
        rows = list(csv.reader(StringIO(line), delimiter="|", quotechar='"', strict=True))
    except csv.Error as exc:
        raise ValueError("malformed record quoting") from exc
    if len(rows) != 1:
        raise ValueError("record must occupy one line")
    return Record.from_fields(rows[0])
