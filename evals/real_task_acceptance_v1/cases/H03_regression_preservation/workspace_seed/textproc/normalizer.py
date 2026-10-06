"""提供稳定的文本规范化模式。"""

from __future__ import annotations


# 把任意空白折叠为一个普通空格，保持旧模式共用的基础行为
def _collapse_whitespace(text: str) -> str:
    return " ".join(text.split())


# 按既有 mode 执行文本规范化；slug 是本题待新增模式
def normalize(text: str, mode: str = "plain") -> str:
    base = _collapse_whitespace(text)
    if mode == "plain":
        return base
    if mode == "lower":
        return base.lower()
    if mode == "upper":
        return base.upper()
    raise ValueError(f"unknown mode: {mode}")
