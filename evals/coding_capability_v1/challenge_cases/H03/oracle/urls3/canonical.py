from posixpath import normpath
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit


def canonical_url(raw: str) -> str:
    parsed = urlsplit(raw)
    scheme = parsed.scheme.lower()
    if scheme not in {"http", "https"} or not parsed.hostname:
        raise ValueError("absolute http(s) URL required")
    host = parsed.hostname.lower()
    port = parsed.port
    if port is not None and not (
        (scheme == "http" and port == 80) or (scheme == "https" and port == 443)
    ):
        host = f"{host}:{port}"
    path = normpath(parsed.path or "/")
    if not path.startswith("/"):
        path = "/" + path
    query = urlencode(sorted(parse_qsl(parsed.query, keep_blank_values=True)))
    return urlunsplit((scheme, host, path, query, ""))
