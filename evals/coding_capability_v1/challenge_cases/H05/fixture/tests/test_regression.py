from profile5.repository import round_trip


def test_v2_round_trip_remains_supported():
    assert (
        round_trip({"version": 2, "display_name": "A", "tags": [], "active": False})["active"]
        is False
    )
