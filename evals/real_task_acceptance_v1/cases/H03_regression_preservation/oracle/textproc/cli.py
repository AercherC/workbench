"""H03 CLI 的正确实现。"""

from __future__ import annotations

import argparse

from .normalizer import normalize


# 让 CLI 同时暴露新 slug 和旧模式
def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Normalize text")
    parser.add_argument("text")
    parser.add_argument(
        "--mode", choices=("plain", "lower", "upper", "slug"), default="plain"
    )
    args = parser.parse_args(argv)
    print(normalize(args.text, args.mode))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
