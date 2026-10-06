from locator1.api import resolve
from locator1.legacy import canonical_key


def test_unknown_and_legacy_contracts_remain_stable():
    assert resolve("missing") is None
    assert canonical_key("  MixedCase ") == "MixedCase"
