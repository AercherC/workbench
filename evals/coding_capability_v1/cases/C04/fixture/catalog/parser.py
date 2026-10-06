"""配置值解析。"""


def parse_enabled(value: str) -> bool:
    """解析配置文件中的布尔文本。"""
    return bool(value)
