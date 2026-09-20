from __future__ import annotations

import argparse
import json
from collections.abc import Sequence

from .service import ReportService


# 解析参数并打印报告执行计划。
def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--config")
    args = parser.parse_args(argv)
    print(json.dumps(ReportService().request_plan(args.config), sort_keys=True))
    return 0
