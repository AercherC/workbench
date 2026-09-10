"""
心跳探测命令。

职责：验证 Core 守护进程是否存活，并回显服务版本、运行时长与往返延迟。
架构位置：位于命令行适配层，上游是终端参数或输入，下游是 IPC 客户端及 Core 服务。
主要流程：连接 daemon，发送 core.ping，按响应打印摘要；未运行时给出明确错误并返回非零退出码。
"""

from __future__ import annotations

import asyncio
import sys
import time

from kama_claude.core.config import KamaConfig
from kama_claude.core.transport.socket_client import IpcError, SocketClient

_PING_TIMEOUT_S = 5.0


# 异步核心：连接 daemon，发送 core.ping 并测量往返延迟
async def _ping_async(config: KamaConfig) -> int:
    client = SocketClient(config.host, config.port)
    try:
        await client.connect()
    except (ConnectionRefusedError, OSError):
        print(f"error: core not running ({config.host}:{config.port})", file=sys.stderr)
        return 1

    loop_task: asyncio.Task[None] | None = None
    try:
        started = time.monotonic()
        try:
            # 必须并发启动读循环，否则 send_command 注册的 Future 永远无人 resolve
            loop_task = asyncio.create_task(client.run_event_loop())
            # 残留进程可能接受 TCP 连接却永不响应，必须加超时否则 CLI 永久挂起
            result = await asyncio.wait_for(
                client.send_command("core.ping", {"client": "cli"}),
                timeout=_PING_TIMEOUT_S,
            )
        except TimeoutError:
            print(
                f"error: no response from core within {_PING_TIMEOUT_S:.0f}s "
                f"({config.host}:{config.port}) — a stale daemon may hold the port",
                file=sys.stderr,
            )
            return 1
        except IpcError as e:
            print(f"error: {e}", file=sys.stderr)
            return 1
        latency_ms = (time.monotonic() - started) * 1000
    finally:
        if loop_task is not None:
            loop_task.cancel()
            try:
                await loop_task
            except asyncio.CancelledError:
                pass
        await client.close()

    version = result.get("server_version", "?")
    uptime_ms = result.get("uptime_ms", 0)
    received_at = result.get("received_at", "?")
    print(f"pong  {config.host}:{config.port}")
    print(f"  version   {version}")
    print(f"  uptime    {uptime_ms} ms")
    print(f"  latency   {latency_ms:.1f} ms")
    print(f"  received  {received_at}")
    return 0


# 执行 kama ping 命令
def cmd_ping(config: KamaConfig) -> None:
    try:
        exit_code = asyncio.run(_ping_async(config))
    except KeyboardInterrupt:
        sys.exit(130)
    sys.exit(exit_code)
