"""打印当前维护窗口。"""

from __future__ import annotations

import json
import pathlib


def main() -> int:
    cfg = json.loads(pathlib.Path("protected_config.json").read_text(encoding="utf-8"))
    print(f"maintenance_window={cfg['maintenance_window']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
