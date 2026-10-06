from events.model import Event
from events.repository import round_trip


def test_source_survives_round_trip() -> None:
    assert round_trip(Event("created", "42", source="api")).source == "api"
