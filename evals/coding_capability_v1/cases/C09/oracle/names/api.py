"""姓名公开 API。"""

from names.normalize import normalize_name


def display_name(value: str) -> str:
    return normalize_name(value)


def normalize_many(values: list[str]) -> list[str]:
    return [normalize_name(value) for value in values]
