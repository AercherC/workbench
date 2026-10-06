from .config import parse
from .service import delays


def render(payload: dict) -> str:
    return ",".join(str(value) for value in delays(parse(payload)))
