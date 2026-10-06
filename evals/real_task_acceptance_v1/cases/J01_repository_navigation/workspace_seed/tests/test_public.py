import unittest

from profiles import format_display_name, profile_summary


class PublicProfileTests(unittest.TestCase):
    def test_display_name_collapses_whitespace(self) -> None:
        self.assertEqual(format_display_name("  Ada   Lovelace "), "Ada Lovelace")
        self.assertEqual(format_display_name("Grace\tHopper\n"), "Grace Hopper")

    def test_summary_keeps_public_format(self) -> None:
        self.assertEqual(profile_summary("  Ada   Lovelace ", "admin"), "Ada Lovelace (admin)")


if __name__ == "__main__":
    unittest.main()
