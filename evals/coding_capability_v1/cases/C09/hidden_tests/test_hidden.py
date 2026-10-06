from names.api import display_name, normalize_many
from names.normalize import normalize_name


def test_single_authoritative_normalizer() -> None:
    assert normalize_name("  aLAN  tURING ") == "Alan Turing"
    assert normalize_many(["  aLAN  tURING "]) == [display_name("  aLAN  tURING ")]
