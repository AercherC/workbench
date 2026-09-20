"""Oracle CSV parser preserving quoting and caller-selected delimiters."""

import csv


def parse_record(text: str, delimiter: str = ",") -> list[str]:
    """解析一条 CSV 记录，并把 delimiter 交给标准 CSV parser。"""

    if len(delimiter) != 1:
        raise ValueError("delimiter must be one character")
    return next(csv.reader([text], delimiter=delimiter))
