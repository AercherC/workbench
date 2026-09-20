import unittest

from users import lookup_user


class UserPublicTests(unittest.TestCase):
    def test_new_api_can_include_inactive_users(self) -> None:
        self.assertEqual(
            lookup_user("u2", include_inactive=True),
            {"id": "u2", "name": "Grace", "status": "inactive"},
        )


if __name__ == "__main__":
    unittest.main()
