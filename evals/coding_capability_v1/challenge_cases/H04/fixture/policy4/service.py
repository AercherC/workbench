from .model import Rule


def authorize(rules: list[Rule], subject: str, action: str) -> bool:
    return any(rule.subject == subject and rule.action == action for rule in rules)


def audit(rules: list[Rule], subject: str, action: str) -> tuple[bool, list[int]]:
    return authorize(rules, subject, action), []
