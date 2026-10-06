from tasks.cli import main


def test_no_filter_prints_every_task(capsys) -> None:
    assert main([]) == 0
    assert len(capsys.readouterr().out.splitlines()) == 3
