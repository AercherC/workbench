from tasks.cli import main


def test_status_filter(capsys) -> None:
    assert main(["--status", "done"]) == 0
    assert capsys.readouterr().out.splitlines() == ["test:done"]
