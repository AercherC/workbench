from copy import deepcopy


def _merge(current: dict, layer: dict) -> dict:
    result = deepcopy(current)
    for key, value in layer.items():
        if value is None:
            result.pop(key, None)
        elif isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = _merge(result[key], value)
        else:
            result[key] = deepcopy(value)
    return result


def merge_layers(layers: list[dict]) -> dict:
    result = {}
    for layer in layers:
        result = _merge(result, layer)
    return result
