import pytest
from policy4.codec import decode
from policy4.service import authorize


def test_wildcards_allow_and_invalid_effects_reject():
    assert (
        authorize([decode({"subject": "*", "action": "*", "effect": "allow"})], "u", "write")
        is True
    )
    for payload in (
        {"subject": "", "action": "read", "effect": "allow"},
        {"subject": "u", "action": "read", "effect": "maybe"},
    ):
        with pytest.raises(ValueError):
            decode(payload)
