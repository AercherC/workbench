from projection10.model import Event
from projection10.service import project


def test_revision_idempotency_and_withdrawal():
    events = [
        Event("e1", "a", 1, "deposit", 10),
        Event("e1", "a", 1, "deposit", 10),
        Event("e2", "a", 2, "withdraw", 3),
    ]
    assert project(events) == {"a": 7}
