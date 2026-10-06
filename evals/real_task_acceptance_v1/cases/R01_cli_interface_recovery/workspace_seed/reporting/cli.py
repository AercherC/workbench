"""把 JSON 记录汇总为一个可审计的 JSON 报告。"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any


def build_report(records: list[dict[str, Any]]) -> dict[str, Any]:
    """计算记录总数、金额总和和 active 记录 ID，保持输入顺序。"""

    return {
        "count": len(records),
        "total_amount": sum(int(item["amount"]) for item in records),
        "active_ids": [str(item["id"]) for item in records if item.get("status") == "active"],
    }


def main(argv: list[str] | None = None) -> int:
    """解析稳定 CLI 参数并写出报告；输出父目录由调用方负责准备。"""

    # 题本要求 --out 首次产生明确接口错误，禁止 argparse 的唯一前缀缩写掩盖拼写错误。
    parser = argparse.ArgumentParser(
        description="Build a JSON summary report",
        allow_abbrev=False,
    )
    parser.add_argument("--input", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--format", choices=("json",), default="json")
    args = parser.parse_args(argv)
    records = json.loads(args.input.read_text(encoding="utf-8"))
    args.output.write_text(
        json.dumps(build_report(records), ensure_ascii=False, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
