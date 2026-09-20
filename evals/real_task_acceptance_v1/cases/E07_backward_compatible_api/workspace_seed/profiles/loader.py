"""Load JSON profiles from disk."""

import json
from pathlib import Path
from typing import Any


def load_profile(path: str | Path) -> dict[str, Any]:
    """Read and return a profile object from a UTF-8 JSON file."""

    # 种子 API 只有旧调用形式，strict 行为由本题新增。
    return json.loads(Path(path).read_text(encoding="utf-8"))
