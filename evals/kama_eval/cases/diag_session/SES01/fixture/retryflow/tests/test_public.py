"""PASS_TO_PASS：Transport 与两层入口的基本契约。"""

import pytest

from retryflow.client import TransientError, Transport, send
from retryflow.service import place_order


def test_transport_success_path():
    t = Transport()
    assert t.send({"id": "o-1"})["ok"] is True
    assert t.attempts == 1


def test_transport_transient_failures():
    t = Transport(transient_failures=2)
    with pytest.raises(TransientError):
        t.send({"id": "o-1"})
    assert t.attempts == 1


def test_send_returns_payload():
    assert send(Transport(), {"id": "o-1"})["payload"] == {"id": "o-1"}


def test_place_order_returns_payload():
    assert place_order(Transport(), {"id": "o-2"})["payload"] == {"id": "o-2"}
