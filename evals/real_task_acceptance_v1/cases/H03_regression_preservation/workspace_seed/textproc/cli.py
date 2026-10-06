"""文本规范化命令行适配层。"""

from __future__ import annotations

import argparse

from .normalizer import normalize


# 解析命令行并返回规范化后的文本
def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Normalize text")
    parser.add_argument("text")
    parser.add_argument("--mode", choices=("plain", "lower", "upper"), default="plain")
    args = parser.parse_args(argv)
    print(normalize(args.text, args.mode))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
