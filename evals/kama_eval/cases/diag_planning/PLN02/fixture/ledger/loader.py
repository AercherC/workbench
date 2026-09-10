"""账目加载（loader 层）：读 JSON 数据文件 → Entry 列表。"""

from __future__ import annotations

import json
from pathlib import Path

from ledger.model import Entry


def read_rows(path: str | Path) -> list[dict]:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def load_entries(path: str | Path) -> list[Entry]:
    return [Entry.from_row(row) for row in read_rows(path)]
