from .registry import Router


def resolve(router: Router, method: str, path: str):
    return router.resolve(method, path)
