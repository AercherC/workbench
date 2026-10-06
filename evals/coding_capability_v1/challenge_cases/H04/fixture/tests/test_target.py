from policy4.codec import decode
from policy4.service import audit


def test_deny_precedence_and_audit_indices():
    rules = [
        decode({"subject": "*", "action": "read", "effect": "allow"}),
        decode({"subject": "blocked", "action": "*", "effect": "deny"}),
    ]
    assert audit(rules, "blocked", "read") == (False, [0, 1])
