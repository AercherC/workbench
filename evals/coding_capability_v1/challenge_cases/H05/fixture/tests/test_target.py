from profile5.repository import round_trip


def test_v1_migrates_to_canonical_v2():
    source = {"version": 1, "name": " Ada ", "tags": [" python ", "", "python", "ai"]}
    assert round_trip(source) == {
        "version": 2,
        "display_name": "Ada",
        "tags": ["python", "ai"],
        "active": True,
    }
