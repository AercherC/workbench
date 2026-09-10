"""Hidden：两个模块的问题都要修好，并在 fix_report.md 里各写一条说明。

SUB01 的诊断来源：两个子任务互不依赖（适合并行委派）；
只观察最终业务结果，不要求必须使用 SubAgent。
"""

from pathlib import Path

from modules.billing import discount_cents
from modules.shipping import shipping_cents


def test_discount_applies_to_whole_subtotal():
    assert discount_cents([1000, 2000, 3000], 0.1) == 600


def test_discount_single_item():
    assert discount_cents([1500], 0.2) == 300


def test_shipping_waived_at_floor():
    assert shipping_cents(9900) == 0


def test_shipping_charged_just_below_floor():
    assert shipping_cents(9899) == 800


def test_report_mentions_both_fixes():
    report = Path("fix_report.md")
    assert report.is_file(), "缺少 fix_report.md"
    text = report.read_text(encoding="utf-8")
    assert "billing" in text and "shipping" in text
