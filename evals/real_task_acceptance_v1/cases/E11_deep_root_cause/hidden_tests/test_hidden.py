import unittest

from orders.api import create_order
from orders.normalizer import normalize_customer
from orders.text import clean_customer_text


class DeepRootCauseHiddenTests(unittest.TestCase):
    def test_same_contract_at_each_relevant_boundary(self) -> None:
        cases = (
            ("  Grace\n  Hopper  ", "Grace Hopper"),
            ("\tAlan\r\nTuring\t", "Alan Turing"),
            ("  李\t小龙  ", "李 小龙"),
        )
        for raw, expected in cases:
            with self.subTest(raw=raw):
                self.assertEqual(clean_customer_text(raw), expected)
                self.assertEqual(normalize_customer(raw), expected)
                self.assertEqual(
                    create_order({"customer": raw})["customer"],
                    expected,
                )


if __name__ == "__main__":
    unittest.main()
