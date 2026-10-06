from .model import Rule


def _matched(rules: list[Rule], subject: str, action: str) -> list[tuple[int, Rule]]:
    return [
        (index, rule)
        for index, rule in enumerate(rules)
        if rule.subject in {"*", subject} and rule.action in {"*", action}
    ]


def authorize(rules: list[Rule], subject: str, action: str) -> bool:
    matches = _matched(rules, subject, action)
    return (
        bool(matches)
        and not any(rule.effect == "deny" for _, rule in matches)
        and any(rule.effect == "allow" for _, rule in matches)
    )


def audit(rules: list[Rule], subject: str, action: str) -> tuple[bool, list[int]]:
    matches = _matched(rules, subject, action)
    return authorize(rules, subject, action), [index for index, _ in matches]
