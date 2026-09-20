from __future__ import annotations

import asyncio
import json
import sys
import time
from pathlib import Path
from typing import Any

from kama_claude.core.config import KamaConfig
from kama_claude.core.transport.socket_client import IpcError, SocketClient


class StdoutPrinter:
    # 接收 dict 格式的事件并将运行进度格式化打印到终端
    def __init__(self) -> None:
        self._inline = False  # True while LLM tokens are mid-line
        self._run_start: float = 0.0

    # 若当前行有未换行的 token，补一个换行符
    def _ensure_newline(self) -> None:
        if self._inline:
            print()
            self._inline = False

    # 根据事件 type 字段分发并格式化打印到 stdout/stderr
    async def handle(self, event: dict[str, Any]) -> None:
        t = event.get("type", "")

        if t == "run.started":
            self._run_start = time.monotonic()
            print(f"[run] {event.get('run_id', '')}")

        elif t == "step.started":
            self._ensure_newline()
            print(f"[step {event.get('step')}] planning...")

        elif t == "llm.token":
            print(event.get("token", ""), end="", flush=True)
            self._inline = True

        elif t == "llm.usage":
            # 每次调用的真实消耗：Anthropic 协议 input_tokens 不含缓存命中，cache_read 单列
            cached = event.get("cache_read_input_tokens", 0)
            cached_str = f" (+{cached} cached)" if cached else ""
            self._ensure_newline()
            print(
                f"[llm] in {event.get('input_tokens', 0)}{cached_str}"
                f" / out {event.get('output_tokens', 0)}"
            )

        elif t == "tool.call_started":
            self._ensure_newline()
            params_str = json.dumps(event.get("params", {}), ensure_ascii=False)
            print(f"[tool] {event.get('tool_name', '')} {params_str}")

        elif t == "tool.call_finished":
            # Windows 默认 GBK 控制台无法编码 Unicode 勾号；CLI 输出保持 ASCII，
            # 避免展示层异常杀死 IPC reader。
            print(f"[tool] {event.get('tool_name', '')} OK  {event.get('elapsed_ms')}ms")

        elif t == "tool.call_failed":
            print(
                f"[tool] {event.get('tool_name', '')} ERROR  {event.get('error_message', '')}",
                file=sys.stderr,
            )

        elif t == "permission.requested":
            self._ensure_newline()
            tool = event.get("tool_name", "")
            tool_use_id = event.get("tool_use_id", "")
            print(
                f"[permission] pending  tool={tool}  id={tool_use_id}; "
                "waiting for an explicit permission.respond"
            )

        elif t == "permission.granted":
            self._ensure_newline()
            print(
                f"[permission] granted  id={event.get('tool_use_id', '')} "
                f"decision={event.get('decision', '')}"
            )

        elif t == "permission.denied":
            self._ensure_newline()
            print(
                f"[permission] denied  id={event.get('tool_use_id', '')} "
                f"reason={event.get('reason', 'explicit')}",
                file=sys.stderr,
            )

        elif t == "step.finished":
            self._ensure_newline()
            print(f"[step {event.get('step')}] done")

        elif t == "run.finished":
            self._ensure_newline()
            elapsed = time.monotonic() - self._run_start
            cached = event.get("cache_read_input_tokens", 0)
            cached_str = f" (+{cached} cached)" if cached else ""
            print(
                f"[run] {event.get('status', '')}  {event.get('steps')} steps  {elapsed:.1f}s"
                f"  tokens: {event.get('input_tokens', 0)} in{cached_str}"
                f" / {event.get('output_tokens', 0)} out"
            )


# 异步核心：连接 daemon，订阅事件，触发 run，等待 run.finished
async def _run_async(
    goal: str,
    config: KamaConfig,
    *,
    local_rta_permissions: bool = False,
) -> int:
    client = SocketClient(config.host, config.port)
    try:
        await client.connect()
    except (ConnectionRefusedError, OSError):
        print(f"error: core not running ({config.host}:{config.port})", file=sys.stderr)
        return 1

    printer = StdoutPrinter()
    finished = asyncio.Event()
    exit_code = 0

    async def on_event(event: dict[str, Any]) -> None:
        nonlocal exit_code
        await printer.handle(event)
        if local_rta_permissions and event.get("type") == "permission.requested":
            print("error: unattended permission invariant violated", file=sys.stderr)
            exit_code = 1
            finished.set()
        if event.get("type") == "run.finished":
            if event.get("status") != "success":
                exit_code = 1
            finished.set()

    client.on_event(on_event)
    loop_task = asyncio.create_task(client.run_event_loop())

    try:
        await client.send_command(
            "event.subscribe",
            {
                "topics": ["run.*", "step.*", "tool.*", "llm.*", "permission.*"],
                "scope": "global",
            },
        )
        # fallback 必须在 client 侧解析；Core 的 cwd 是 daemon 启动目录，不能拿来猜项目根
        workspace_path = str(Path.cwd().resolve())
        await client.send_command(
            "agent.run",
            {
                "goal": goal,
                "workspace_path": workspace_path,
                "permission_mode": "full_access" if local_rta_permissions else "ask",
                "permission_interaction": (
                    "unattended" if local_rta_permissions else "interactive"
                ),
            },
        )
    except IpcError as e:
        print(f"error: {e}", file=sys.stderr)
        loop_task.cancel()
        await client.close()
        return 1

    # reader 提前结束时必须立即失败；否则后台 task 已死而 finished 永远不会 set，
    # CLI 会把 transport/presentation 错误伪装成无限等待。
    finished_wait = asyncio.create_task(finished.wait())
    done, _ = await asyncio.wait(
        {finished_wait, loop_task},
        return_when=asyncio.FIRST_COMPLETED,
    )
    if loop_task in done and not finished.is_set():
        reason = client.termination_reason or "unknown"
        details = [f"reason={reason}", f"events={client.event_count}"]
        if client.last_event_type is not None:
            details.append(f"last_event={client.last_event_type}")
        if client.last_run_id is not None:
            details.append(f"last_run_id={client.last_run_id}")
        if client.termination_exception is not None:
            details.append(f"exception={client.termination_exception}")
        print(
            "error: event stream terminated before run.finished ("
            + "; ".join(details)
            + ")",
            file=sys.stderr,
        )
        finished_wait.cancel()
        try:
            await finished_wait
        except asyncio.CancelledError:
            pass
        await client.close()
        return 1

    finished_wait.cancel()
    try:
        await finished_wait
    except asyncio.CancelledError:
        pass

    loop_task.cancel()
    try:
        await loop_task
    except asyncio.CancelledError:
        pass

    await client.close()
    return exit_code


# 执行 kama run --goal "..." 命令
def cmd_run(goal: str, config: KamaConfig, *, local_rta_permissions: bool = False) -> None:
    try:
        exit_code = asyncio.run(
            _run_async(goal, config, local_rta_permissions=local_rta_permissions)
        )
    except KeyboardInterrupt:
        sys.exit(130)
    sys.exit(exit_code)

