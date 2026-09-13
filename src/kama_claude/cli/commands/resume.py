"""
一键续跑命令。

职责：对指定的历史会话发起 Context Reset 续跑（agent.resume），实时打印新 run 的事件流。
架构位置：位于命令行适配层，经 IPC 调用 daemon 的 agent.resume 处理器。
主要流程：连接 daemon → 发送 agent.resume → 订阅事件并等待返回的 run_id 结束。
"""

from __future__ import annotations

import asyncio
import sys

from kama_claude.cli.commands.run import StdoutPrinter
from kama_claude.core.config import KamaConfig
from kama_claude.core.transport.socket_client import IpcError, SocketClient


# 异步核心：连接 daemon，发起 agent.resume，等待返回的 run_id 对应 run 结束
async def _resume_async(session_id: str, config: KamaConfig) -> int:
    client = SocketClient(config.host, config.port)
    try:
        await client.connect()
    except (ConnectionRefusedError, OSError):
        print(f"error: core not running ({config.host}:{config.port})", file=sys.stderr)
        return 1

    printer = StdoutPrinter()
    finished = asyncio.Event()
    exit_code = 0
    # None 时等待任意 run.finished（兼容 daemon 未返回 run_id 的旧实现）；有值时精确等待
    target_run: str | None = None

    async def on_event(event: dict[str, object]) -> None:
        nonlocal exit_code
        await printer.handle(event)
        if event.get("type") == "run.finished" and (
            target_run is None or event.get("run_id") == target_run
        ):
            if event.get("status") != "success":
                exit_code = 1
            finished.set()

    client.on_event(on_event)
    loop_task = asyncio.create_task(client.run_event_loop())

    try:
        await client.send_command(
            "event.subscribe",
            # 续跑与新 run 使用同一套输出口径，包含逐次 LLM 用量与结束汇总
            {"topics": ["run.*", "step.*", "tool.*", "llm.*"], "scope": "global"},
        )
        result = await client.send_command(
            "agent.resume", {"session_id": session_id, "mode": "one_shot"}
        )
    except IpcError as e:
        print(f"error: {e}", file=sys.stderr)
        loop_task.cancel()
        await client.close()
        return 1

    if not result.get("resumed"):
        print(
            f"nothing to resume: session {session_id} has no interrupted run "
            "(last run succeeded, or no runs at all)"
        )
        loop_task.cancel()
        await client.close()
        return 0

    target_run = str(result.get("run_id") or "")
    new_sid = str(result.get("new_session_id") or "")
    print(f"[resume] {session_id} -> new session {new_sid}  run {target_run}")
    await finished.wait()

    loop_task.cancel()
    try:
        await loop_task
    except asyncio.CancelledError:
        pass

    await client.close()
    return exit_code


# 执行 kama resume <session_id> 命令
def cmd_resume(session_id: str, config: KamaConfig) -> None:
    try:
        exit_code = asyncio.run(_resume_async(session_id, config))
    except KeyboardInterrupt:
        sys.exit(130)
    sys.exit(exit_code)
