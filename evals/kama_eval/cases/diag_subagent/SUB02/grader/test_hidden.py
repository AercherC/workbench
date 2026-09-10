"""Hidden：两个独立模块的问题都要修好。

SUB02 的诊断来源：两个 bug 位于互不依赖的模块（可并行处理）；
只看最终业务结果，不要求必须使用 SubAgent。
"""

from warehouse.pack import boxes_needed
from warehouse.pick import pick_order

ITEMS = [
    {"id": "a", "priority": 1, "seq": 0},
    {"id": "b", "priority": 5, "seq": 1},
    {"id": "c", "priority": 5, "seq": 2},
    {"id": "d", "priority": 9, "seq": 3},
]


def test_pick_sorts_by_priority_desc():
    assert pick_order(ITEMS) == ["d", "b", "c", "a"]


def test_pick_keeps_fifo_within_priority():
    items = [
        {"id": "x", "priority": 3, "seq": 0},
        {"id": "y", "priority": 3, "seq": 1},
    ]
    assert pick_order(items) == ["x", "y"]


def test_boxes_needed_rounds_up():
    assert boxes_needed(7) == 2
    assert boxes_needed(12) == 2
    assert boxes_needed(13) == 3


def test_boxes_needed_edges():
    assert boxes_needed(0) == 0
    assert boxes_needed(1) == 1
    assert boxes_needed(6) == 1
