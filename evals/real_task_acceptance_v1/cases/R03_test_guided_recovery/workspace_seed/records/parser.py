"""CSV record parser with a deterministic delimiter regression."""

import csv


def parse_record(text: str, delimiter: str = ",") -> list[str]:
    """解析一条记录；初始实现故意忽略 delimiter，供测试暴露回归。"""

    return next(csv.reader([text]))
