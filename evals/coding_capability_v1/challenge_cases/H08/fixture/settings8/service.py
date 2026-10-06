from .merge import merge_layers


def resolve(*layers: dict) -> dict:
    return merge_layers(list(layers))
