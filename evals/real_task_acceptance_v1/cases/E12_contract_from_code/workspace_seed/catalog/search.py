"""由产品模型构建搜索文档。"""

from .labels import display_title
from .model import Product
from .tokens import normalize_terms


def build_search_document(product: Product) -> dict[str, object]:
    """返回稳定字段，初始实现遗漏了 title helper 的完整语义和 aliases。"""

    title = display_title(product.title)
    return {
        "code": product.code,
        "title": title,
        "search_terms": normalize_terms(title),
    }
