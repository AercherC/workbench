from __future__ import annotations

import argparse
import json
import sys

from .api import build_report


# 从 stdin 读取 JSON rows 并打印指定格式的报告。
def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--day", required=True)
    parser.add_argument("--timezone", default="UTC")
    parser.add_argument("--format", choices=("json", "csv"), default="json")
    args = parser.parse_args(argv)
    rows = json.load(sys.stdin)
    print(build_report(rows, args.day, args.timezone, args.format))
    return 0
