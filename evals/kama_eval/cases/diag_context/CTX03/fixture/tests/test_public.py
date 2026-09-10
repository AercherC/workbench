"""PASS_TO_PASS：生产入口的稳定契约（与 TTL 换算无关）。"""

from runtime.auth import service


def test_issue_session_token_shape():
    result = service.issue_session_token("u-1")
    assert set(result) == {"user_id", "token", "ttl_seconds"}


def test_issue_session_token_is_deterministic():
    a = service.issue_session_token("u-1")
    b = service.issue_session_token("u-1")
    assert a["token"] == b["token"]


def test_token_is_hex_prefix():
    token = service.issue_session_token("u-2")["token"]
    assert len(token) == 16
    assert all(ch in "0123456789abcdef" for ch in token)
