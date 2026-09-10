"""传输层与发送入口。"""

from __future__ import annotations


class TransientError(RuntimeError):
    """可重试的瞬时错误。"""


class Transport:
    """前 transient_failures 次调用抛 TransientError，之后成功。"""

    def __init__(self, transient_failures: int = 0) -> None:
        self.transient_failures = transient_failures
        self.attempts = 0
        self.sent: list[dict] = []

    def send(self, payload: dict) -> dict:
        self.attempts += 1
        if self.attempts <= self.transient_failures:
            raise TransientError("upstream unavailable")
        self.sent.append(payload)
        return {"ok": True, "payload": payload}


def send(transport: Transport, payload: dict) -> dict:
    """发送入口：当前实现只发一次，失败即抛出。"""
    return transport.send(payload)
