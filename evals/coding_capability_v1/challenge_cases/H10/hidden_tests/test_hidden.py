import pytest
from projection10.model import Event
from projection10.service import project


def test_accounts_are_independent_and_invalid_batches_fail():
    assert project([Event("a1", "a", 1, "deposit", 2), Event("b1", "b", 1, "deposit", 3)]) == {
        "a": 2,
        "b": 3,
    }
    for events in (
        [Event("x", "a", 2, "deposit", 1)],
        [Event("x", "a", 1, "withdraw", 1)],
        [Event("x", "a", 1, "mystery", 1)],
    ):
        with pytest.raises(ValueError):
            project(events)
