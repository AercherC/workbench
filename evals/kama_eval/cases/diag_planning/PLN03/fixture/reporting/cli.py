"""命令行入口：打印汇总报表。

用法：python -m reporting.cli
"""
from __future__ import annotations

from pathlib import Path

from reporting.core import build_summary, load_rows

DATA = Path(__file__).resolve().parents[1] / "data" / "sample.json"


def main(argv: list[str] | None = None) -> int:
    summary = build_summary(load_rows(DATA))
    for item in summary:
        print(f"{item['name']}={item['amount']:.2f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
