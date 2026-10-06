"""旧版格式化器，作为真实兼容调用方。"""


def render(parts: list[tuple[str, str]]) -> str:
    return ",".join(op + version for op, version in parts)
