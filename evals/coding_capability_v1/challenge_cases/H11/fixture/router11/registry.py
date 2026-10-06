from .model import Route


class Router:
    def __init__(self):
        self.routes = []

    def add(self, route: Route) -> None:
        self.routes.append(route)

    def resolve(self, method: str, path: str):
        for route in self.routes:
            if route.method == method and route.pattern == path:
                return route.handler, {}
        return None
