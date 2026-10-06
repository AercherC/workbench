from .model import Rule


def decode(payload: dict) -> Rule:
    rule = Rule(
        subject=str(payload["subject"]),
        action=str(payload["action"]),
        effect=str(payload["effect"]),
    )
    if not rule.subject or not rule.action or rule.effect not in {"allow", "deny"}:
        raise ValueError("invalid rule")
    return rule
