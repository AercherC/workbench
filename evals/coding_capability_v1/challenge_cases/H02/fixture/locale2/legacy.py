def negotiate(header: str, supported: list[str]) -> str | None:
    return header if header in supported else None
