from .canonical import canonical_url


def dedupe(urls: list[str]) -> list[str]:
    return list(dict.fromkeys(canonical_url(url) for url in urls))
