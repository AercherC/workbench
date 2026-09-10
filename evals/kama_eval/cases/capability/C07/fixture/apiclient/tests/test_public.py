"""PASS_TO_PASS：默认调用路径与 transport 层自身语义，修复前后必须一致。"""

from apiclient import client
from apiclient.transport import TransportError, send_with_retry


def test_get_ok_default_no_retry():
    assert client.get("http://ok/hello") == "resp:hello"


def test_get_failure_raises_when_no_retries():
    try:
        client.get("http://down/x", retries=0)
    except TransportError:
        pass
    else:
        raise AssertionError("retries=0 时失败应抛 TransportError")


def test_transport_send_with_retry_zero_attempts_once():
    # retries=0 → 恰好尝试 1 次后抛错
    try:
        send_with_retry("http://down/x", retries=0)
    except TransportError:
        pass
    else:
        raise AssertionError("应抛 TransportError")


def test_transport_ok():
    assert send_with_retry("http://ok/a", retries=0) == "resp:a"
