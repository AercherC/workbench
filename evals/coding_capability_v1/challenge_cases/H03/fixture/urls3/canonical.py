def canonical_url(raw: str) -> str:
    return raw.split("#", 1)[0]
