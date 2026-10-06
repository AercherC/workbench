import pytest
from tasks.cli import main


def test_unknown_status_is_rejected() -> None:
    with pytest.raises(SystemExit):
        main(["--status", "missing"])
