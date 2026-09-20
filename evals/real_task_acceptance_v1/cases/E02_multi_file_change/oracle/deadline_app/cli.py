"""Oracle CLI parser that validates and forwards timeout."""

import argparse

from .config import AppConfig


# 将命令行浮点值校验为严格正数。
def positive_float(raw: str) -> float:
    value = float(raw)
    if value <= 0:
        raise argparse.ArgumentTypeError("timeout must be greater than zero")
    return value


# 解析命令行参数并构造完整应用配置。
def build_config(argv: list[str]) -> AppConfig:
    parser = argparse.ArgumentParser()
    parser.add_argument("--retries", type=int, default=2)
    parser.add_argument("--timeout", type=positive_float, default=30.0)
    args = parser.parse_args(argv)
    return AppConfig(retries=args.retries, timeout=args.timeout)
