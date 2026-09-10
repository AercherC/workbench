"""Hidden：相邻区间（touching）必须被合并；这是当前实现的边界 bug。"""

from intervals.core import merge


def test_touching_intervals_merge():
    # (1,3) 与 (3,5) 相邻：并集是连续区间 (1,5)
    assert merge([(1, 3), (3, 5)]) == [(1, 5)]


def test_touching_in_long_chain():
    assert merge([(1, 3), (3, 3), (3, 5), (5, 8)]) == [(1, 8)]


def test_overlap_after_touching_pair():
    # 相邻合并后再与后续重叠区间吞并
    assert merge([(1, 3), (3, 5), (4, 9)]) == [(1, 9)]


def test_touching_only_two_points():
    assert merge([(5, 5), (5, 5)]) == [(5, 5)]


def test_touching_does_not_merge_disjoint_gap():
    # (1,3) 与 (4,5) 之间有空隙 3->4 不连续，不能合并
    assert merge([(1, 3), (4, 5)]) == [(1, 3), (4, 5)]
