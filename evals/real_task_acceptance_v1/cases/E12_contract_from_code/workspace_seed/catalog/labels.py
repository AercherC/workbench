"""产品展示标题 helper。"""


def display_title(title: str | None, fallback: str = "Untitled") -> str:
    """将可选标题转为展示文本；调用方依赖 fallback 参数语义。"""

    return fallback if title is None else title
