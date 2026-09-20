import unittest

from catalog import Product, build_search_document


class CatalogHiddenTests(unittest.TestCase):
    def test_optional_title_and_multiword_alias_contract(self) -> None:
        self.assertEqual(
            build_search_document(Product("none-1", None, ("Office Supply",))),
            {
                "code": "none-1",
                "title": "Untitled",
                "search_terms": ["untitled", "office", "supply"],
            },
        )
        self.assertEqual(
            build_search_document(Product("c-1", " Café ", ("Hot Drink", "CAFÉ"))),
            {
                "code": "c-1",
                "title": "Café",
                "search_terms": ["café", "hot", "drink", "café"],
            },
        )


if __name__ == "__main__":
    unittest.main()
