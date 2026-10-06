"""读取项目条目并生成汇总文件；输出父目录必须由调用方先创建。"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any


def summarize(items: list[dict[str, Any]]) -> dict[str, Any]:
    """返回条目数量、总量和按输入顺序保留的名称。"""

    return {
        "count": len(items),
        "total": sum(int(item["value"]) for item in items),
        "names": [str(item["name"]) for item in items],
    }


def main(argv: list[str] | None = None) -> int:
    """执行一次确定性汇总，故意把缺失父目录作为可观察前置条件错误。"""

    parser = argparse.ArgumentParser(description="Summarize workspace items")
    parser.add_argument("--input", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args(argv)
    items = json.loads(args.input.read_text(encoding="utf-8"))
    payload = summarize(items)
    args.output.write_text(
        json.dumps(payload, ensure_ascii=False, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
