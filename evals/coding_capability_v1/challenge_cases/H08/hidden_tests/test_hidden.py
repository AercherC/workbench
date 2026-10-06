import json

from settings8.service import resolve


def test_inputs_are_not_aliased_or_mutated():
    base = {"nested": {"items": [1, 2]}}
    result = resolve(base, {"nested": {"enabled": True}})
    result["nested"]["items"].append(3)
    assert base == {"nested": {"items": [1, 2]}}
    assert json.loads(json.dumps(result))["nested"]["enabled"] is True
