"""用真实文件 checkpoint 验证提示覆盖在独立进程恢复后仍传入 Provider。"""

from __future__ import annotations

import asyncio
import importlib.util
import json
import sys
import uuid
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "src"))

from kama_claude.core.config import KamaConfig  # noqa: E402
from kama_claude.core.context import DEFAULT_AGENT_SYSTEM_PROMPT  # noqa: E402
from kama_claude.core.events.bus import EventBus  # noqa: E402
from kama_claude.core.llm.types import LlmResponse, ToolCallBlock  # noqa: E402
from kama_claude.core.permissions.manager import PermissionManager  # noqa: E402
from kama_claude.core.runner import AgentRunner  # noqa: E402
from kama_claude.core.run_state import read_run_checkpoint  # noqa: E402
from kama_claude.core.session.model import Session  # noqa: E402
from kama_claude.core.session.store import SessionStore  # noqa: E402


# 复用项目 ScriptedProvider，只把实际发送的 system 字段写入临时验证目录。
def _load_scripted_provider() -> type[Any]:
    helper_path = ROOT / "tests" / "offline_replay.py"
    spec = importlib.util.spec_from_file_location("_phase7b_checkpoint_replay", helper_path)
    if spec is None or spec.loader is None:
        raise RuntimeError("tests/offline_replay.py is unavailable")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module.ScriptedProvider


class _RecordingScriptedProvider:
    """把固定响应交给 ScriptedProvider，并最小记录进程内实际 system 请求。"""

    def __init__(self, scripted_provider: type[Any], responses: list[LlmResponse], trace: Path):
        self._provider = scripted_provider(responses)
        self._trace = trace

    @property
    def requests(self) -> list[dict[str, Any]]:
        return self._provider.requests

    async def chat(self, *args: Any, **kwargs: Any) -> LlmResponse:
        response = await self._provider.chat(*args, **kwargs)
        rows = [
            {
                "run_id": item.get("run_id"),
                "step": item.get("step"),
                "system": item.get("system"),
            }
            for item in self._provider.requests
        ]
        self._trace.write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")
        return response


# 第一进程创建真实 WAITING_PERMISSION checkpoint 后等待外部审批。
async def _create_checkpoint(root: Path, session_id: str, run_id: str) -> None:
    workspace = root / "workspace"
    workspace.mkdir(parents=True, exist_ok=True)
    store = SessionStore(root / "sessions")
    goal = "在工作区创建 recovery-marker.txt"
    session = Session(
        id=session_id,
        mode="chat",
        status="active",
        title=goal[:40],
        created_at="2026-09-28T00:00:00+00:00",
        updated_at="2026-09-28T00:00:00+00:00",
        workspace_path=str(workspace),
    )
    store.write_meta(session)
    store.append_message(session_id, "user", goal)

    scripted_provider = _load_scripted_provider()
    provider = _RecordingScriptedProvider(
        scripted_provider,
        [
            LlmResponse(
                stop_reason="tool_use",
                tool_calls=[
                    ToolCallBlock(
                        id="phase7b-cross-process-write",
                        name="write_file",
                        input={"path": "recovery-marker.txt", "content": "restored"},
                    )
                ],
            )
        ],
        root / "process_a_requests.json",
    )
    manager = PermissionManager(timeout_s=0)
    runner = AgentRunner(KamaConfig(), bus=EventBus(), provider=provider, permission_manager=manager)
    override = DEFAULT_AGENT_SYSTEM_PROMPT + "\n\n" + _variant_text()
    await runner.run_and_capture(
        goal,
        run_id=run_id,
        session=session,
        store=store,
        system_prompt_override=override,
        tool_whitelist=["write_file", "read_file"],
    )


# 第二进程通过 PermissionManager 恢复审批，再调用原 run 的 Core 恢复入口。
async def _resume_checkpoint(root: Path, session_id: str, tool_use_id: str) -> None:
    store = SessionStore(root / "sessions")
    session = store.read_meta(session_id)
    scripted_provider = _load_scripted_provider()
    provider = _RecordingScriptedProvider(
        scripted_provider,
        [
            LlmResponse(
                stop_reason="tool_use",
                tool_calls=[
                    ToolCallBlock(
                        id="phase7b-cross-process-read",
                        name="read_file",
                        input={"path": "recovery-marker.txt"},
                    )
                ],
            ),
            LlmResponse(stop_reason="end_turn", text="恢复并验证完成。"),
        ],
        root / "process_b_requests.json",
    )
    manager = PermissionManager(timeout_s=0)
    runner = AgentRunner(KamaConfig(), bus=EventBus(), provider=provider, permission_manager=manager)
    loop = asyncio.get_running_loop()
    resumed: asyncio.Future[dict[str, Any]] = loop.create_future()

    async def continue_original_run(request: dict[str, Any]) -> None:
        outcome = await runner.resume_pending_permission(request, session=session, store=store)
        if not resumed.done():
            resumed.set_result(
                {"status": outcome.status, "reason": outcome.reason, "result": outcome.result}
            )

    manager.set_resume_callback(continue_original_run)
    restored = manager.restore_run_states(root / "sessions")
    if restored != 1:
        raise RuntimeError(f"expected one recoverable run, got {restored}")
    ack = manager.respond(tool_use_id, "allow_once")
    if not ack.ok:
        raise RuntimeError(f"permission recovery was not accepted: {ack.status}")
    outcome = await asyncio.wait_for(resumed, timeout=15)
    (root / "process_b_outcome.json").write_text(
        json.dumps({"restored": restored, "ack_status": ack.status, **outcome}, ensure_ascii=False),
        encoding="utf-8",
    )


# 从现有提示附加文件读取内容，确保恢复检查和 A/B trial 使用同一字节来源。
def _variant_text() -> str:
    return (Path(__file__).with_name("prompt_variant.txt")).read_text(encoding="utf-8").strip()


# 子进程入口只接收操作名、隔离目录与恢复身份，不读取或打印凭据。
def main() -> None:
    phase, root_raw, session_id, run_id, tool_use_id = sys.argv[1:6]
    root = Path(root_raw)
    if phase == "create":
        asyncio.run(_create_checkpoint(root, session_id, run_id))
    elif phase == "resume":
        asyncio.run(_resume_checkpoint(root, session_id, tool_use_id))
    else:
        raise ValueError(f"unknown checkpoint phase: {phase}")


if __name__ == "__main__":
    main()
