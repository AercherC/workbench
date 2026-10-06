import pytest
from retry12.cli import render


def test_no_final_sleep_and_invalid_configurations():
    assert render({"max_attempts": 1}) == ""
    for payload in (
        {"max_attempts": 0},
        {"base_delay": 0},
        {"multiplier": 0.5},
        {"base_delay": 2, "max_delay": 1},
    ):
        with pytest.raises(ValueError):
            render(payload)
