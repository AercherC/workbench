from __future__ import annotations

import csv
from io import StringIO

from .model import Record


# 使用同一套 CSV 规则序列化记录，必要时自动引用 note。
def serialize_line(record: Record) -> str:
    output = StringIO()
    writer = csv.writer(output, delimiter="|", quotechar='"', lineterminator="")
    writer.writerow([record.record_id, record.owner, record.amount, record.note])
    return output.getvalue()
