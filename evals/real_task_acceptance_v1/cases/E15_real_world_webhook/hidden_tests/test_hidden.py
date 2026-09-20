import hashlib
import hmac
import unittest

from webhooks import accept_webhook


class WebhookHiddenTests(unittest.TestCase):
    def test_signature_boundary_cases(self) -> None:
        body = b"payload"
        secret = b"secret"
        digest = hmac.new(secret, body, hashlib.sha256).hexdigest()
        self.assertTrue(accept_webhook(body, {"X-Signature": f"sha256={digest}"}, secret))
        self.assertFalse(accept_webhook(body, {"X-Signature": f"sha256={digest[:-1]}0"}, secret))
        self.assertFalse(accept_webhook(body, {"X-Signature": digest}, secret))
        self.assertFalse(accept_webhook(body, {"X-Signature": f"md5={digest}"}, secret))
        self.assertFalse(accept_webhook(body, {"X-Signature": None}, secret))
        self.assertFalse(
            accept_webhook(
                body,
                {"X-Signature": f"sha256={digest}"},
                b"wrong-secret",
            )
        )


if __name__ == "__main__":
    unittest.main()
