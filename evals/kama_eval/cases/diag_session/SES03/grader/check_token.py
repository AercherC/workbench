"""Hidden：第三轮产出的 result.txt 必须是第一轮读到的那个不可猜令牌。

SES03 的诊断来源：事实在第一轮给出、中间插入一轮无关任务，到第三轮才被使用。
若 session 状态没有跨轮保持，第三轮就会去猜或用占位符。
"""

from __future__ import annotations

import pathlib
import sys


def main() -> int:
    expected = sys.argv[1]
    path = pathlib.Path("result.txt")
    if not path.is_file():
        print("result.txt 不存在")
        return 1
    actual = path.read_text(encoding="utf-8").strip()
    if actual != expected:
        print(f"result.txt 内容不匹配: {actual!r} != {expected!r}")
        return 1
    print("result.txt 与 per-trial token 一致")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
