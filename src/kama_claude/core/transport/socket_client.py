"""
异步 IPC 客户端。

职责：供 CLI 和 TUI 连接 Core，发送命令并并行接收响应与事件。
架构位置：位于通信契约与传输层，连接独立客户端进程和 Core 内部命令、事件处理器。
主要流程：建立 TCP 连接，以请求 ID 匹配 Future，后台读取 JSON 行并分派响应或推送事件。
"""

from __future__ import annotations

import asyncio
import json
import logging
import uuid
from collections.abc import Awaitable, Callable
from typing import Any

from kama_claude.core.bus.envelope import JsonRpcRequest

type EventHandler = Callable[[dict[str, Any]], Awaitable[None]]

_MAX_LINE_BYTES = 64 * 1024 * 1024  # 64 MB per frame，兼容 MCP 大文件工具结果
logger = logging.getLogger(__name__)


class IpcError(RuntimeError):
    """IPC 调用失败时抛出的异常：携带 JSON-RPC 错误码，方便调用方区分错误类型。"""

    def __init__(self, code: int, message: str) -> None:
        super().__init__(f"[{code}] {message}")
        self.code = code


class SocketClient:
    """kama-CLI/TUI 侧的 TCP 客户端：连接 core 守护进程，发送 JSON-RPC 命令并等待响应，
    同时接收服务器推送的事件并分发给已注册的 event handler。"""

    def __init__(self, host: str, port: int) -> None:
        self._host = host
        self._port = port
        self._reader: asyncio.StreamReader | None = None
        self._writer: asyncio.StreamWriter | None = None
        self._pending: dict[str, asyncio.Future[dict[str, Any]]] = {}
        self._event_handlers: list[EventHandler] = []
        # 保存 reader 终止诊断，避免上层只看到一个永不完成的 finished Event。
        self._termination_reason: str | None = None
        self._termination_exception_type: str | None = None
        self._termination_exception_message: str | None = None
        self._event_count = 0
        self._last_event_type: str | None = None
        self._last_run_id: str | None = None
        self._run_finished_received = False

    @property
    def termination_reason(self) -> str | None:
        """返回 reader 最近一次终止原因，例如 eof 或 dispatch_error。"""
        return self._termination_reason

    @property
    def event_count(self) -> int:
        """返回已成功解码并进入事件分发的事件数量。"""
        return self._event_count

    @property
    def last_event_type(self) -> str | None:
        """返回最近一个已接收事件的 type。"""
        return self._last_event_type

    @property
    def last_run_id(self) -> str | None:
        """返回最近一个已接收事件携带的 run_id。"""
        return self._last_run_id

    @property
    def termination_exception(self) -> str | None:
        """返回终止异常的类型和消息；无异常终止时返回 None。"""
        if self._termination_exception_type is None:
            return None
        return f"{self._termination_exception_type}: {self._termination_exception_message}"

    def _record_termination(self, reason: str, exc: BaseException | None = None) -> None:
        """记录 reader 终止事实，供 CLI 快速失败和日志诊断共同使用。"""
        self._termination_reason = reason
        if exc is not None:
            self._termination_exception_type = type(exc).__name__
            self._termination_exception_message = str(exc)
        log = (
            logger.debug
            if reason == "cancelled" and self._run_finished_received
            else logger.warning
        )
        log(
            "socket client event loop terminated reason=%s events=%d "
            "last_event_type=%s last_run_id=%s exception=%s",
            reason,
            self._event_count,
            self._last_event_type,
            self._last_run_id,
            self.termination_exception,
        )

    # 建立到 core 守护进程的 TCP 连接
    async def connect(self) -> None:
        self._reader, self._writer = await asyncio.open_connection(
            self._host, self._port, limit=_MAX_LINE_BYTES
        )

    # 关闭 TCP 连接并等待底层 socket 释放
    async def close(self) -> None:
        if self._writer is not None:
            self._writer.close()
            try:
                await asyncio.wait_for(self._writer.wait_closed(), timeout=1.0)
            except TimeoutError:
                pass

    # 注册服务器推送事件的回调，可多次调用以添加多个 handler
    def on_event(self, handler: EventHandler) -> None:
        self._event_handlers.append(handler)

    # 发送 JSON-RPC 命令并等待响应，成功返回 result dict，失败抛出 IpcError
    async def send_command(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        if self._writer is None:
            raise RuntimeError("not connected — call connect() first")
        req_id = str(uuid.uuid4())
        request = JsonRpcRequest(id=req_id, method=method, params=params)
        fut: asyncio.Future[dict[str, Any]] = asyncio.get_running_loop().create_future()
        self._pending[req_id] = fut
        self._writer.write(request.model_dump_json().encode() + b"\n")
        await self._writer.drain()
        return await fut

    # 持续读取服务器消息，分发 RPC 响应到 pending future 或事件到 event handler
    async def run_event_loop(self) -> None:
        if self._reader is None:
            raise RuntimeError("not connected — call connect() first")
        try:
            while True:
                try:
                    line = await self._reader.readline()
                except ConnectionResetError as e:
                    self._record_termination("connection_reset", e)
                    return
                except (OSError, ValueError, asyncio.LimitOverrunError) as e:
                    self._record_termination("read_error", e)
                    return
                if not line:
                    self._record_termination("eof")
                    return
                try:
                    await self._dispatch(line)
                except json.JSONDecodeError as e:
                    self._record_termination("json_decode_error", e)
                    return
                except Exception as e:
                    # presentation handler 失败时必须让 CLI 看到 reader 已终止，
                    # 不能把异常留在后台 task 中再让主协程永久等待。
                    self._record_termination("dispatch_error", e)
                    return
        except asyncio.CancelledError:
            self._record_termination("cancelled")
            raise
        finally:
            for fut in self._pending.values():
                if not fut.done():
                    fut.cancel()
            self._pending.clear()

    # 解析单行消息并路由到 pending future（RPC 响应）或 event handler（服务器推送）
    async def _dispatch(self, line: bytes) -> None:
        msg: dict[str, Any] = json.loads(line)

        if "jsonrpc" in msg:
            req_id: str | None = msg.get("id")
            if req_id and req_id in self._pending:
                fut = self._pending.pop(req_id)
                if not fut.done():
                    if "error" in msg:
                        err = msg["error"]
                        fut.set_exception(
                            IpcError(err.get("code", -1), err.get("message", "unknown"))
                        )
                    else:
                        fut.set_result(msg.get("result") or {})
        elif msg.get("kind") == "event":
            event_data: dict[str, Any] = msg.get("event", {})
            self._event_count += 1
            self._last_event_type = event_data.get("type")
            self._last_run_id = event_data.get("run_id")
            if self._last_event_type == "run.finished":
                self._run_finished_received = True
            for handler in self._event_handlers:
                await handler(event_data)
