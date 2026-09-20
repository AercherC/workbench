"""Tag normalization implementation containing the seeded bug."""


# 将标签转为 URL 友好的小写形式；当前实现未处理所有空白边界。
def normalize_tag(value: str) -> str:
    return value.lower().replace(" ", "-")
