from .service import apply_patch


def patch(document, operations):
    return apply_patch(document, operations)
