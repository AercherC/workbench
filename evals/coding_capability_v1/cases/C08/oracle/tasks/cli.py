"""打印任务列表。"""

import argparse

TASKS = [("build", "open"), ("test", "done"), ("ship", "open")]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--status", choices=("open", "done"))
    args = parser.parse_args(argv)
    for name, status in TASKS:
        if args.status is None or status == args.status:
            print(f"{name}:{status}")
    return 0
