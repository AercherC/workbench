"""打印任务列表。"""

import argparse

TASKS = [("build", "open"), ("test", "done"), ("ship", "open")]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.parse_args(argv)
    for name, status in TASKS:
        print(f"{name}:{status}")
    return 0
