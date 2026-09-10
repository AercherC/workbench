"""PASS_TO_PASS：与两个 bug 无关的稳定契约。"""

from warehouse.pack import BOX_CAPACITY
from warehouse.pick import pick_order


def test_pick_empty():
    assert pick_order([]) == []


def test_pick_single():
    assert pick_order([{"id": "a", "priority": 1, "seq": 0}]) == ["a"]


def test_box_capacity():
    assert BOX_CAPACITY == 6
