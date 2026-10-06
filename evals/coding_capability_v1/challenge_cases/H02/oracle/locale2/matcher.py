def _preferences(header: str):
    result = []
    for position, raw in enumerate(header.split(",")):
        parts = [part.strip() for part in raw.split(";")]
        tag = parts[0].lower()
        if not tag:
            continue
        quality = 1.0
        try:
            for parameter in parts[1:]:
                if parameter.lower().startswith("q="):
                    quality = float(parameter[2:])
            if not 0 <= quality <= 1:
                continue
        except ValueError:
            continue
        if quality > 0:
            result.append((-quality, position, tag))
    return [tag for _, _, tag in sorted(result)]


def negotiate(header: str, supported: list[str]) -> str | None:
    indexed = [(value, value.lower()) for value in supported]
    for requested in _preferences(header):
        if requested == "*":
            return supported[0] if supported else None
        for original, lowered in indexed:
            if lowered == requested:
                return original
        primary = requested.split("-", 1)[0]
        for original, lowered in indexed:
            if lowered.split("-", 1)[0] == primary:
                return original
    return None
