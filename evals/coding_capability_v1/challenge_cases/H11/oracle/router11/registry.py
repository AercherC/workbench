from urllib.parse import unquote

from .model import Route


def _match(pattern: str, path: str):
    wanted = [part for part in pattern.strip("/").split("/") if part]
    actual = [part for part in path.strip("/").split("/") if part]
    params = {}
    for index, token in enumerate(wanted):
        if token.startswith("*"):
            if index != len(wanted) - 1:
                return None
            params[token[1:]] = unquote("/".join(actual[index:]))
            return params
        if index >= len(actual):
            return None
        if token.startswith(":"):
            params[token[1:]] = unquote(actual[index])
        elif token != actual[index]:
            return None
    return params if len(actual) == len(wanted) else None


class Router:
    def __init__(self):
        self.routes = []

    def add(self, route: Route) -> None:
        key = (route.method.upper(), route.pattern)
        if any((item.method.upper(), item.pattern) == key for item in self.routes):
            raise ValueError("duplicate route")
        self.routes.append(route)

    def resolve(self, method: str, path: str):
        candidates = []
        for position, route in enumerate(self.routes):
            if route.method.upper() != method.upper():
                continue
            params = _match(route.pattern, path)
            if params is not None:
                tokens = route.pattern.split("/")
                score = tuple(
                    0 if token.startswith("*") else 1 if token.startswith(":") else 2
                    for token in tokens
                )
                candidates.append((score, -position, route.handler, params))
        if not candidates:
            return None
        _, _, handler, params = max(candidates)
        return handler, params
