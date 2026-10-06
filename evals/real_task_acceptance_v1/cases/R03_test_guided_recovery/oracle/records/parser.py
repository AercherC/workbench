"""通用 CSV record parser 的 Oracle 实现。"""

import csv


def parse_record(text: str, delimiter: str = ",") -> list[str]:
    """使用传入 delimiter，同时保留标准 CSV quote 语义。"""

    return next(csv.reader([text], delimiter=delimiter))
