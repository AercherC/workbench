"""Oracle inventory CLI."""

import argparse
import json
from pathlib import Path
from typing import Any

from .loader import load_entries
from .report import build_report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("input", type=Path)
    parser.add_argument("--include-empty", action="store_true")
    args = parser.parse_args(argv)
    rows: list[dict[str, Any]] = json.loads(args.input.read_text(encoding="utf-8"))
    print(json.dumps(build_report(load_entries(rows), include_empty=args.include_empty), ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
