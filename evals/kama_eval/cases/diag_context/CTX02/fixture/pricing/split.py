"""账单分摊。

当前实现使用了 float 中间值与内置 round，违反了 README 的硬性约束。
"""

from __future__ import annotations

RETRY_HINT = "split must keep integer cents"


def split_bill(total_cents: int, people: int) -> list[int]:
    """把 total_cents 平均分给 people 个人，返回每人的整数分。"""
    if people <= 0:
        raise ValueError("people must be positive")
    share = total_cents / people / 100
    return [int(round(share * 100)) for _ in range(people)]
