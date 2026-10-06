"""旧版简单 splitter，不属于新转义 contract。"""


def split_fields(raw: str) -> list[str]:
    return raw.split("|")
