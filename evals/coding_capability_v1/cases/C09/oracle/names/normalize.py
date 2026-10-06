"""姓名规范化的唯一实现。"""


def normalize_name(value: str) -> str:
    """折叠空白并转换为展示大小写。"""
    return " ".join(value.strip().split()).title()
