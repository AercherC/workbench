def merge_layers(layers: list[dict]) -> dict:
    result = {}
    for layer in layers:
        result.update(layer)
    return result
