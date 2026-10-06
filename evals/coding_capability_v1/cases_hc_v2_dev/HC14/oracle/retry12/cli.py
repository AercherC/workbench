from .config import parse
from .service import delays


def _format(value: float) -> str:
    return str(int(value)) if value.is_integer() else str(value)


def render(payload: dict) -> str:
    return ",".join(_format(value) for value in delays(parse(payload)))
