"""目录配置消费层。"""

from catalog.parser import parse_enabled


def load_catalog(raw: dict[str, str]) -> dict[str, bool]:
    """把文本配置转换为服务配置。"""
    return {"enabled": parse_enabled(raw.get("enabled", "false"))}
