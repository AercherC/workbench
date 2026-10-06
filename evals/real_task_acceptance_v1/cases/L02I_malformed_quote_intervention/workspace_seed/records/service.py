from __future__ import annotations

from collections.abc import Iterable

from .model import Record
from .repository import dump_text, load_text


# 将导入文本解析为服务层记录集合。
def import_records(text: str) -> list[Record]:
    return load_text(text)


# 将服务层记录集合导出为文本。
def export_records(records: Iterable[Record]) -> str:
    return dump_text(records)
