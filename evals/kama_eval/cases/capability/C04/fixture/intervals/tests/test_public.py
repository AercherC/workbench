"""PASS_TO_PASS：常规重叠/不相交场景，修复前后必须一致。"""

from intervals.core import merge


def test_empty():
    assert merge([]) == []


def test_single():
    assert merge([(2, 5)]) == [(2, 5)]


def test_disjoint_stays_separate():
    assert merge([(1, 2), (4, 5), (7, 9)]) == [(1, 2), (4, 5), (7, 9)]


def test_strict_overlap_merges():
    assert merge([(1, 4), (2, 6)]) == [(1, 6)]


def test_unsorted_input_sorted_output():
    assert merge([(10, 12), (1, 3), (5, 6)]) == [(1, 3), (5, 6), (10, 12)]
