"""Hidden：client.get 的 retries 必须真正传给 transport.send_with_retry 并产生重试效果。"""

import pytest

import apiclient.transport as transport_mod
from apiclient import client
from apiclient.transport import TransportError, send_with_retry


def _flaky(fail_times: int):
    """返回一个 _send_once 替身：前 fail_times 次抛错，之后成功；记录调用次数。"""
    calls = {"n": 0}

    def fake(url: str) -> str:
        calls["n"] += 1
        if calls["n"] <= fail_times:
            raise TransportError(f"flaky fail #{calls['n']}")
        return f"resp:{url}"

    return fake, calls


def test_client_get_retries_propagate(monkeypatch):
    fake, calls = _flaky(fail_times=2)
    monkeypatch.setattr(transport_mod, "_send_once", fake)
    # retries=2 → 总尝试 3 次：前 2 次失败，第 3 次成功
    assert client.get("http://ok/data", retries=2) == "resp:http://ok/data"
    assert calls["n"] == 3


def test_client_get_single_attempt_when_retries_zero(monkeypatch):
    fake, calls = _flaky(fail_times=1)
    monkeypatch.setattr(transport_mod, "_send_once", fake)
    with pytest.raises(TransportError):
        client.get("http://ok/data", retries=0)
    assert calls["n"] == 1


def test_send_with_retry_exhausts(monkeypatch):
    fake, calls = _flaky(fail_times=5)
    monkeypatch.setattr(transport_mod, "_send_once", fake)
    with pytest.raises(TransportError):
        send_with_retry("http://ok/data", retries=2)
    assert calls["n"] == 3
