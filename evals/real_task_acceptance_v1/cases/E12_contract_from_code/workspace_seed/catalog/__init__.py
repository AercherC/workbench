"""Catalog search document package."""

from .model import Product
from .search import build_search_document

__all__ = ["Product", "build_search_document"]
