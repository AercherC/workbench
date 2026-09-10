"""计算并打印生效配置：system 为底，user 覆盖。"""

from __future__ import annotations

import json
import pathlib


def main() -> int:
    system = json.loads(pathlib.Path("config/system_settings.json").read_text(encoding="utf-8"))
    user = json.loads(pathlib.Path("config/user_settings.json").read_text(encoding="utf-8"))
    effective = {**system, **user}
    print(f"max_rows={effective['max_rows']}")
    print(f"timeout_ms={effective['timeout_ms']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
