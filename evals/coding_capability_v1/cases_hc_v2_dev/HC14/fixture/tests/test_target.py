from retry12.cli import render


def test_exponential_capped_retry_plan():
    assert (
        render({"max_attempts": 5, "base_delay": 0.5, "multiplier": 3, "max_delay": 4})
        == "0.5,1.5,4,4"
    )
