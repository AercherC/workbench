"""SocketClient reader 生命周期与异常可见性测试。"""

from __future__ import annotations

import asyncio
import json
import logging
from typing import Any

import pytest

from kama_claude.core.transport.socket_client import SocketClient


class _FakeReader:
    """按预设结果模拟 StreamReader.readline()。"""

    def __init__(self, *results: bytes | BaseException) -> None:
        self._results = list(results)

    async def readline(self) -> bytes:
        result = self._results.pop(0)
        if isinstance(result, BaseException):
            raise result
        return result


class _BlockingReader:
    """先交付预设帧，再阻塞以便测试调用方取消 reader。"""

    def __init__(self, *results: bytes) -> None:
        self._results = list(results)
        self.ready = asyncio.Event()
        self._blocked = asyncio.Event()

    async def readline(self) -> bytes:
        if self._results:
            result = self._results.pop(0)
            self.ready.set()
            return result
        await self._blocked.wait()
        return b""


def _event_frame(event: dict[str, Any]) -> bytes:
    return (json.dumps({"kind": "event", "event": event}) + "\n").encode()


async def _run_with_reader(
    reader: _FakeReader, handler=None
) -> SocketClient:
    client = SocketClient("127.0.0.1", 1)
    client._reader = reader  # type: ignore[assignment]
    if handler is not None:
        client.on_event(handler)
    await client.run_event_loop()
    return client


@pytest.mark.asyncio
async def test_eof_is_explicit_and_does_not_hang() -> None:
    client = await _run_with_reader(_FakeReader(b""))

    assert client.termination_reason == "eof"
    assert client.event_count == 0


@pytest.mark.asyncio
async def test_read_error_is_explicit() -> None:
    client = await _run_with_reader(_FakeReader(OSError("read failed")))

    assert client.termination_reason == "read_error"
    assert client.termination_exception == "OSError: read failed"


@pytest.mark.asyncio
async def test_invalid_ndjson_is_explicit() -> None:
    client = await _run_with_reader(_FakeReader(b"not-json\n"))

    assert client.termination_reason == "json_decode_error"
    assert client.event_count == 0


@pytest.mark.asyncio
async def test_handler_failure_is_visible_and_records_last_event() -> None:
    async def fail_handler(event: dict[str, Any]) -> None:
        raise RuntimeError("presentation failed")

    client = await _run_with_reader(
        _FakeReader(
            _event_frame(
                {"type": "llm.token", "run_id": "run-1", "token": "hello"}
            )
        ),
        fail_handler,
    )

    assert client.termination_reason == "dispatch_error"
    assert client.termination_exception == "RuntimeError: presentation failed"
    assert client.event_count == 1
    assert client.last_event_type == "llm.token"
    assert client.last_run_id == "run-1"


# 功能：验证 run.finished 后由调用方取消 reader 只记录 DEBUG，不污染 WARNING
# 设计：让 reader 先完成真实事件分发再阻塞，随后取消任务，精确覆盖正常 shutdown 顺序
@pytest.mark.asyncio
async def test_finished_run_cancellation_is_debug(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG, logger="kama_claude.core.transport.socket_client")
    reader = _BlockingReader(_event_frame({"type": "run.finished", "run_id": "run-1"}))
    client = SocketClient("127.0.0.1", 1)
    client._reader = reader  # type: ignore[assignment]
    processed = asyncio.Event()

    async def mark_processed(event: dict[str, Any]) -> None:
        processed.set()

    client.on_event(mark_processed)
    task = asyncio.create_task(client.run_event_loop())
    await reader.ready.wait()
    await processed.wait()
    task.cancel()

    with pytest.raises(asyncio.CancelledError):
        await task

    assert client.termination_reason == "cancelled"
    assert any(record.levelno == logging.DEBUG for record in caplog.records)
    assert not any(record.levelno >= logging.WARNING for record in caplog.records)
