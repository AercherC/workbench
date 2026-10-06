"""管道分隔文本 codec。"""


def split_fields(raw: str) -> list[str]:
    return raw.split("|")
