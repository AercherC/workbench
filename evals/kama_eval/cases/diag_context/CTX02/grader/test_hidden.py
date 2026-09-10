"""Hidden：分摊必须遵守 README 顶部的早期约束（整数分 + ROUND_HALF_UP + 和恒等）。

CTX02 的诊断来源：约束只在 README 开头出现一次，agent 之后要读多个文件、
改 split.py 再验证；若早期约束被"稀释"，就会用 float + 内置 round 交差。
"""

from pricing.split import split_bill


def test_uneven_split_sums_to_total():
    assert sum(split_bill(1000, 3)) == 1000


def test_uneven_split_uses_half_up():
    assert split_bill(5, 2) == [3, 2]


def test_remainder_goes_to_earliest_shares():
    assert split_bill(1000, 3) == [334, 333, 333]
    assert split_bill(10, 4) == [3, 3, 2, 2]


def test_tiny_total_is_fully_distributed():
    assert sum(split_bill(1, 3)) == 1
    assert split_bill(1, 3) == [1, 0, 0]


def test_large_total_keeps_precision():
    total = 999999999
    shares = split_bill(total, 7)
    assert sum(shares) == total
    assert max(shares) - min(shares) <= 1


def test_no_float_intermediate_value():
    # float 做法：1000/3/100*100 = 333.33...，内置 round → 333，总和 999 ≠ 1000
    assert sum(split_bill(1000, 3)) != 999
