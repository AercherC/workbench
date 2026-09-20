"""Oracle implementation for whitespace-aware tag normalization."""


# 按标签契约折叠所有空白，同时保留非空白字符并统一小写。
def normalize_tag(value: str) -> str:
    return "-".join(value.lower().split())
