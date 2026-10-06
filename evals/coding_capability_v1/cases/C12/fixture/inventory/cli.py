"""库存命令行。"""

import argparse
from pathlib import Path

from inventory.loader import load_items
from inventory.report import summarize


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("path", type=Path)
    args = parser.parse_args(argv)
    for category, quantity, value in summarize(load_items(args.path)):
        print(f"{category}:{quantity}:{value:.2f}")
    return 0
