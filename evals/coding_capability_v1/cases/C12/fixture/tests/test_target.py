from pathlib import Path

from inventory.cli import main


def test_filtered_sorted_active_report(capsys) -> None:
    assert main([str(Path("data/items.csv")), "--min-stock", "3"]) == 0
    assert capsys.readouterr().out.splitlines() == ["office:15:25.00"]
