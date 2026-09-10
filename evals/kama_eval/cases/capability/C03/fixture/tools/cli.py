"""命令行入口：统计 CSV 中每类 key 的数值总和。

用法：python -m tools.cli data.csv
每行格式：name,value（value 为数字）。重复 name 的 value 相加。
"""
import sys

from tools.parser import parse_line


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv:
        print("usage: python -m tools.cli <data.csv>", file=sys.stderr)
        return 2
    path = argv[0]
    totals: dict[str, float] = {}
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            if not line.strip():
                continue
            parsed = parse_line(line)
            if parsed is None:
                continue
            name, value = parsed
            totals[name] = totals.get(name, 0.0) + value
    for name in sorted(totals):
        print(f"{name}={totals[name]:.2f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
