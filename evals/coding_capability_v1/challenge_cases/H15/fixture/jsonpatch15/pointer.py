def tokens(path: str) -> list[str]:
    if not path.startswith("/"):
        raise ValueError("invalid pointer")
    return path[1:].split("/")
