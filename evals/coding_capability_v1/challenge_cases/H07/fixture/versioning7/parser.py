"""版本约束 parser。"""


def parse_constraint(raw: str) -> list[tuple[str, str]]:
    text = raw.strip()
    if not text:
        raise ValueError("empty constraint")
    for operator in (">=", "<=", "==", ">", "<"):
        if text.startswith(operator):
            return [(operator, text[len(operator) :].strip())]
    return [("==", text)]
