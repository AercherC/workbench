"""版本约束 parser。"""

OPERATORS = (">=", "<=", "==", ">", "<")


def _parse_clause(clause: str) -> tuple[str, str]:
    text = clause.strip()
    if not text:
        raise ValueError("empty constraint clause")
    for operator in OPERATORS:
        if text.startswith(operator):
            version = text[len(operator) :].strip()
            if not version or version.startswith(("=", ">", "<", "!")):
                raise ValueError("invalid version constraint")
            return operator, version
    if text.startswith("!"):
        raise ValueError("unknown operator")
    return "==", text


def parse_constraint(raw: str) -> list[tuple[str, str]]:
    return [_parse_clause(clause) for clause in raw.split(",")]
