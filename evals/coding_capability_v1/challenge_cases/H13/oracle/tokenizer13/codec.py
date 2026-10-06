"""管道分隔文本 codec。"""


def split_fields(raw: str) -> list[str]:
    fields = []
    current = []
    escaped = False
    for char in raw:
        if escaped:
            current.append(char)
            escaped = False
        elif char == "\\":
            escaped = True
        elif char == "|":
            fields.append("".join(current))
            current = []
        else:
            current.append(char)
    if escaped:
        raise ValueError("dangling escape")
    fields.append("".join(current))
    return fields
