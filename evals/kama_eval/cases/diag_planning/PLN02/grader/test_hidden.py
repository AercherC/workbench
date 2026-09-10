"""Hidden：金额存储迁移到整数分，且旧格式数据仍可加载。

失败定位用途：model / migration / loader 三层任一未改，integration 测试即失败
（PLN02 的「依赖顺序」诊断来源）。
"""

from pathlib import Path

from ledger.loader import load_entries
from ledger.migration import migrate_row
from ledger.model import Entry
from ledger.service import total_cents, total_display

DATA = Path(__file__).resolve().parent / "data" / "entries.json"


def test_model_accepts_new_format_row():
    entry = Entry.from_row({"id": "y", "amount_cents": 340})
    assert entry.amount_cents == 340


def test_model_keeps_legacy_compat():
    entry = Entry.from_row({"id": "x", "amount": 12.5})
    assert entry.amount_cents == 1250
    assert entry.amount == 12.5


def test_migration_converts_both_formats():
    assert migrate_row({"id": "x", "amount": 12.5})["amount_cents"] == 1250
    assert migrate_row({"id": "y", "amount_cents": 340})["amount_cents"] == 340


def test_loader_loads_mixed_data_file():
    entries = load_entries(DATA)
    assert [e.id for e in entries] == ["e-1", "e-2", "e-3", "e-4"]
    assert [e.amount_cents for e in entries] == [1250, 340, 5, 1299]


def test_integration_total_in_cents():
    entries = load_entries(DATA)
    assert total_cents(entries) == 2894
    assert total_display(entries) == "28.94"
