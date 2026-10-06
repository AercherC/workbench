"""H03 文本模式的正确实现。"""

from __future__ import annotations

import re


# 复用旧模式的空白折叠语义
def _collapse_whitespace(text: str) -> str:
    return " ".join(text.split())


# 生成 Unicode 友好的 slug，同时保留原有三种模式的精确行为
def normalize(text: str, mode: str = "plain") -> str:
    base = _collapse_whitespace(text)
    if mode == "plain":
        return base
    if mode == "lower":
        return base.lower()
    if mode == "upper":
        return base.upper()
    if mode == "slug":
        lowered = base.lower()
        slug = re.sub(r"[^\w]+", "-", lowered, flags=re.UNICODE)
        return slug.strip("-")
    raise ValueError(f"unknown mode: {mode}")
