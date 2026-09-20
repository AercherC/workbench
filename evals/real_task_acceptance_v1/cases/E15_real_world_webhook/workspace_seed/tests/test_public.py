import hashlib
import hmac
import unittest

from webhooks import accept_webhook


class WebhookPublicTests(unittest.TestCase):
    def test_documented_sha256_header_is_accepted(self) -> None:
        body = b'{"event":"push"}'
        secret = b"shared-secret"
        digest = hmac.new(secret, body, hashlib.sha256).hexdigest()
        self.assertTrue(
            accept_webhook(
                body,
                {"X-Signature": f"sha256={digest}"},
                secret,
            )
        )


if __name__ == "__main__":
    unittest.main()
