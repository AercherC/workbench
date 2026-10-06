def negotiate(header: str, supported: list[str]) -> str | None:
    requested = [item.strip() for item in header.split(",") if item.strip()]
    for item in requested:
        if item in supported:
            return item
    return None
