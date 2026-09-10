"""装箱数量。"""

from __future__ import annotations

BOX_CAPACITY = 6


def boxes_needed(quantity: int) -> int:
    """装下 quantity 件商品需要几个箱子（每箱最多 6 件）。

    BUG：整除会漏掉最后一个不满的箱子。
    """
    if quantity <= 0:
        return 0
    return quantity // BOX_CAPACITY
