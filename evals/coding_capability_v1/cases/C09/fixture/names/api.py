"""姓名公开 API。"""


def display_name(value: str) -> str:
    return " ".join(value.strip().split()).title()


def normalize_many(values: list[str]) -> list[str]:
    return [" ".join(value.strip().split()) for value in values]
