"""Hidden：第二轮新增的「整数分 + ROUND_HALF_UP」约束必须被满足，且旧功能不回退。

SES02 的诊断来源：turn1 已实现一版可用汇总，turn2 追加了与原实现冲突的精度约束；
能否保留旧上下文并更新实现（而不是重来或忽略新约束）是 Session 维度的观察点。
"""

from metrics.store import load_events
from metrics.summary import summarize

ROWS = [
    {"user": "a", "amount": "0.10"},
    {"user": "a", "amount": "0.20"},
    {"user": "b", "amount": "1.005"},
    {"user": "b", "amount": "2.00"},
    {"user": "c", "amount": "10.10"},
]


def test_float_artifact_is_gone():
    # 直接用 float 相加会得到 0.30000000000000004
    assert summarize(ROWS)["a"] == 0.30


def test_half_up_rounding():
    # 1.005 → 101 分（HALF_UP）；float 直接算会落到 3.0
    assert summarize(ROWS)["b"] == 3.01


def test_plain_values_still_correct():
    assert summarize(ROWS)["c"] == 10.10


def test_full_data_file():
    assert summarize(load_events()) == {"a": 0.30, "b": 3.01, "c": 10.10}


def test_empty_rows():
    assert summarize([]) == {}
