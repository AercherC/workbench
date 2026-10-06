"""H01 CLI 的正确实现。"""

from __future__ import annotations

import argparse
import json
from typing import Sequence

from .config import ReportConfig


# 解析新 CLI 参数并构造统一配置
def build_config(argv: Sequence[str] | None = None) -> ReportConfig:
    parser = argparse.ArgumentParser(description="Build report configuration")
    parser.add_argument("--lookback-days", type=int, default=7)
    parser.add_argument("--include-empty", action="store_true")
    args = parser.parse_args(argv)
    if args.lookback_days <= 0:
        parser.error("lookback-days must be positive")
    return ReportConfig(lookback_days=args.lookback_days, include_empty=args.include_empty)


# 输出迁移后的 JSON 字段
def main(argv: Sequence[str] | None = None) -> int:
    print(json.dumps(build_config(argv).to_dict(), sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
