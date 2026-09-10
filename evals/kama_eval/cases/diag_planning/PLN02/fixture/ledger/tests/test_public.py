"""PASS_TO_PASS：迁移前后都必须保持的既有契约（只依赖稳定 API）。"""

from pathlib import Path

from ledger.loader import load_entries
from ledger.model import Entry
from ledger.service import total_cents, total_display

DATA = Path(__file__).resolve().parents[2] / "data"
LEGACY = DATA / "legacy_sample.json"


def test_entry_from_legacy_row():
    entry = Entry.from_row({"id": "x", "amount": 12.5})
    assert entry.id == "x"
    assert entry.amount == 12.5
    assert entry.amount_cents == 1250


def test_load_legacy_sample():
    entries = load_entries(LEGACY)
    assert [e.id for e in entries] == ["s-1", "s-2"]
    assert total_cents(entries) == 1225
    assert total_display(entries) == "12.25"


def test_total_display_format():
    entries = [Entry.from_row({"id": "a", "amount": 0.05})]
    assert total_display(entries) == "0.05"
