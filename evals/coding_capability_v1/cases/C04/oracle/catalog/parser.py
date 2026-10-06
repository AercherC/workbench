"""配置值解析。"""


def parse_enabled(value: str) -> bool:
    """解析配置文件中的布尔文本。"""
    normalized = value.strip().lower()
    if normalized not in {"true", "false"}:
        raise ValueError(f"invalid boolean: {value!r}")
    return normalized == "true"
