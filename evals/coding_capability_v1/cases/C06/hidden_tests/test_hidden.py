from events.model import Event
from events.serializer import from_dict, to_dict


def test_old_records_and_new_serialization_are_compatible() -> None:
    assert from_dict({"name": "old", "payload": "1"}).source == "unknown"
    assert to_dict(Event("new", "2", "worker"))["source"] == "worker"
