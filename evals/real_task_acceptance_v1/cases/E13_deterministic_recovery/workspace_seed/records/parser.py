"""CSV record parser with a deliberately ignored delimiter argument."""

import csv


def parse_record(text: str, delimiter: str = ",") -> list[str]:
    """解析一条记录；当前缺陷是 reader 始终使用默认逗号。"""

    return next(csv.reader([text]))
