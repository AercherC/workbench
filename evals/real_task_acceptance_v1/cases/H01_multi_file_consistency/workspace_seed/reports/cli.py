"""报告配置 CLI。"""

from __future__ import annotations

import argparse
import json
from typing import Sequence

from .config import ReportConfig


# 解析 CLI 配置参数并构造报告配置
def build_config(argv: Sequence[str] | None = None) -> ReportConfig:
    parser = argparse.ArgumentParser(description="Build report configuration")
    parser.add_argument("--window", type=int, default=7)
    parser.add_argument("--include-empty", action="store_true")
    args = parser.parse_args(argv)
    return ReportConfig(window=args.window, include_empty=args.include_empty)


# 输出稳定的 JSON 配置文本，供脚本调用方消费
def main(argv: Sequence[str] | None = None) -> int:
    print(json.dumps(build_config(argv).to_dict(), sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
