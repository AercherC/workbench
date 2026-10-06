from copy import deepcopy


def apply_patch(document, operations: list[dict]):
    return deepcopy(document)
