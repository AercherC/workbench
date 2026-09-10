"""读取事件数据。"""

from __future__ import annotations

import json
from pathlib import Path


def read_rows(path) -> list[dict]:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def load_events(path=None) -> list[dict]:
    if path is None:
        path = Path(__file__).resolve().parents[1] / "data" / "events.json"
    return read_rows(path)
