from .matcher import negotiate


def select_language(header: str, supported: list[str]) -> str | None:
    return negotiate(header, supported)
