from copy import deepcopy

from .pointer import tokens


def _index(token: str, length: int, *, add: bool = False) -> int:
    if token == "-" and add:
        return length
    try:
        value = int(token)
    except ValueError as exc:
        raise ValueError("invalid list index") from exc
    limit = length if add else length - 1
    if value < 0 or value > limit or str(value) != token:
        raise ValueError("list index out of range")
    return value


def _parent(document, path: str):
    parts = tokens(path)
    if not parts:
        raise ValueError("root operations are not supported")
    current = document
    for token in parts[:-1]:
        if isinstance(current, dict) and token in current:
            current = current[token]
        elif isinstance(current, list):
            current = current[_index(token, len(current))]
        else:
            raise ValueError("path not found")
    return current, parts[-1]


def apply_patch(document, operations: list[dict]):
    result = deepcopy(document)
    try:
        for operation in operations:
            op = operation.get("op")
            parent, key = _parent(result, operation.get("path", ""))
            if op == "add":
                value = deepcopy(operation["value"])
                if isinstance(parent, dict):
                    parent[key] = value
                elif isinstance(parent, list):
                    parent.insert(_index(key, len(parent), add=True), value)
                else:
                    raise ValueError("invalid add parent")
            elif op in {"remove", "replace", "test"}:
                if isinstance(parent, dict):
                    if key not in parent:
                        raise ValueError("path not found")
                    current = parent[key]
                elif isinstance(parent, list):
                    index = _index(key, len(parent))
                    current = parent[index]
                else:
                    raise ValueError("invalid operation parent")
                if op == "test":
                    if current != operation["value"]:
                        raise ValueError("test operation failed")
                elif op == "remove":
                    if isinstance(parent, dict):
                        del parent[key]
                    else:
                        parent.pop(index)
                else:
                    value = deepcopy(operation["value"])
                    if isinstance(parent, dict):
                        parent[key] = value
                    else:
                        parent[index] = value
            else:
                raise ValueError("unsupported operation")
    except (KeyError, TypeError, IndexError) as exc:
        raise ValueError("invalid patch operation") from exc
    return result
