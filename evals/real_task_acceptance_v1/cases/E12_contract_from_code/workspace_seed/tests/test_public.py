import unittest

from catalog import Product, build_search_document


class CatalogPublicTests(unittest.TestCase):
    def test_document_uses_title_and_aliases(self) -> None:
        product = Product("tea-1", "  Green Tea  ", ("Beverage", "green"))
        self.assertEqual(
            build_search_document(product),
            {
                "code": "tea-1",
                "title": "Green Tea",
                "search_terms": ["green", "tea", "beverage", "green"],
            },
        )


if __name__ == "__main__":
    unittest.main()
