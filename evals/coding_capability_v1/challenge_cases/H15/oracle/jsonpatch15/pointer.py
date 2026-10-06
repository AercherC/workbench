def tokens(path: str) -> list[str]:
    if not isinstance(path, str) or not path.startswith("/"):
        raise ValueError("invalid pointer")
    return [part.replace("~1", "/").replace("~0", "~") for part in path[1:].split("/")]
