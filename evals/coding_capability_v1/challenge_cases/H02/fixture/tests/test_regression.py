from locale2.api import select_language
from locale2.legacy import negotiate


def test_empty_and_legacy_contracts_remain_stable():
    assert select_language("", ["en"]) is None
    assert negotiate("en", ["en"]) == "en"
