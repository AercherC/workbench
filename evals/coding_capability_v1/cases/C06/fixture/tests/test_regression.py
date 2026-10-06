from events.model import Event
from events.repository import round_trip


def test_existing_fields_still_round_trip() -> None:
    event = round_trip(Event("updated", "7"))
    assert (event.name, event.payload) == ("updated", "7")
