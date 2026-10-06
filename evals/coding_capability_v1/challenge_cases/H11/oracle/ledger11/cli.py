"""CLI 文本输出边界。"""

from .config import parse_currency
from .loader import load
from .service import total


def render(rows: list[dict], currency: str | None = None) -> str:
    selected = parse_currency(currency)
    return f"{selected or 'ALL'}:{total(load(rows), selected)}"
