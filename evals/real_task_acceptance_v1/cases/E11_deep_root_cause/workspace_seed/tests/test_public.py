import unittest

from orders.api import create_order


class OrderPublicTests(unittest.TestCase):
    def test_api_normalizes_customer_through_the_call_chain(self) -> None:
        self.assertEqual(
            create_order({"customer": "  Ada\t\n  Lovelace  "}),
            {"customer": "Ada Lovelace"},
        )


if __name__ == "__main__":
    unittest.main()
