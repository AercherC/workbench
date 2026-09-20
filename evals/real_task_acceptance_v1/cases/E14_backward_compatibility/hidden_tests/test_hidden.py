import unittest

from users.api import lookup_user
from users.report import render_user_line
from users.repository import find_user
from users.service import display_name


class UserCompatibilityHiddenTests(unittest.TestCase):
    def test_legacy_callers_and_new_option_coexist(self) -> None:
        self.assertEqual(display_name("u1"), "Ada")
        self.assertIsNone(display_name("u2"))
        self.assertEqual(render_user_line("u1"), "u1: Ada")
        self.assertEqual(render_user_line("u2"), "missing")
        self.assertEqual(find_user("u2"), None)
        self.assertEqual(find_user("u2", include_inactive=True).status, "inactive")
        self.assertEqual(lookup_user("u1"), {"id": "u1", "name": "Ada", "status": "active"})
        self.assertIsNone(lookup_user("unknown", include_inactive=True))


if __name__ == "__main__":
    unittest.main()
