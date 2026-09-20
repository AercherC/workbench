"""CLI parser seeded without forwarding timeout into the config model."""

import argparse

from .config import AppConfig


# 解析命令行参数并构造应用配置。
def build_config(argv: list[str]) -> AppConfig:
    parser = argparse.ArgumentParser()
    parser.add_argument("--retries", type=int, default=2)
    args = parser.parse_args(argv)
    return AppConfig(retries=args.retries)
