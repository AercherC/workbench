"""稳定版本文本解析。"""


def parse_version(value: str) -> tuple[int, ...]:
    """解析 x.y 或 x.y.z 版本。"""
    parts = value.split(".")
    if len(parts) not in {2, 3} or not all(part.isdigit() for part in parts):
        raise ValueError(f"invalid version: {value}")
    return tuple(int(part) for part in parts)
