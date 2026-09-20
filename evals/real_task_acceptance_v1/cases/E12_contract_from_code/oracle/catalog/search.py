"""Oracle search document builder."""

from .labels import display_title
from .model import Product
from .tokens import normalize_terms


def build_search_document(product: Product) -> dict[str, object]:
    """组合规范化标题和所有 alias，保持输入顺序及重复项。"""

    title = display_title(product.title)
    terms = normalize_terms(title)
    for alias in product.aliases:
        terms.extend(normalize_terms(alias))
    return {"code": product.code, "title": title, "search_terms": terms}
