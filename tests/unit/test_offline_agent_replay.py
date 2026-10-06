"""通过本地响应回放验证 AgentLoop 与内置文件工具的关键路径。"""

from __future__ import annotations

from pathlib import Path

from pydantic import BaseModel

from kama_claude.core.context import ExecutionContext
from kama_claude.core.events.bus import EventBus
from kama_claude.core.llm.types import LlmResponse, ToolCallBlock
from kama_claude.core.loop import AgentLoop
from kama_claude.core.tools.builtin.write_file import WriteFileTool
from kama_claude.core.tools.registry import ToolRegistry
from tests.offline_replay import OFFLINE_REPLAY_LABEL, ScriptedProvider


# 为测试构造绑定临时 workspace 的真实工具注册表和事件采集器。
def _loop_for_workspace(
    workspace: Path,
    provider: ScriptedProvider,
) -> tuple[AgentLoop, list[BaseModel]]:
    events: list[BaseModel] = []
    bus = EventBus()

    # 收集真实 AgentLoop 发布的工具生命周期事件，供离线断言使用。
    async def collect(event: BaseModel) -> None:
        events.append(event)

    bus.subscribe(collect)
    registry = ToolRegistry(workspace_root=workspace)
    registry.register(WriteFileTool(workspace=workspace))
    return AgentLoop(provider, registry, bus, workspace=workspace), events


# 功能：验证离线回放经真实 AgentLoop 和 write_file 工具完成文件写入
# 设计：固定 tool_use→end_turn 两步响应，并断言本地副作用和回放标签同时成立，明确该结果不可计入能力分数
async def test_offline_replay_executes_real_tool_and_marks_evidence(tmp_path: Path) -> None:
    provider = ScriptedProvider(
        [
            LlmResponse(
                stop_reason="tool_use",
                tool_calls=[
                    ToolCallBlock(
                        id="offline-write-1",
                        name="write_file",
                        input={"path": "result.txt", "content": "replayed"},
                    )
                ],
            ),
            LlmResponse(stop_reason="end_turn", text="done"),
        ]
    )
    loop, events = _loop_for_workspace(tmp_path, provider)
    context = ExecutionContext(run_id="offline-success", goal="write result", max_steps=4)

    await loop.run(context)

    assert context.status == "success"
    assert (tmp_path / "result.txt").read_text(encoding="utf-8") == "replayed"
    assert sum(event.type == "tool.call_finished" for event in events) == 1  # type: ignore[attr-defined]
    assert provider.evaluation_mode == OFFLINE_REPLAY_LABEL
    assert provider.evidence_metadata() == {
        "evaluation_mode": OFFLINE_REPLAY_LABEL,
        "capability_score_eligible": False,
        "requests_replayed": 2,
    }


# 功能：验证真实结构化写工具拒绝越界路径后，回放可依据工具错误恢复
# 设计：第一响应尝试写到 workspace 外、第二响应改写到内部文件，检查错误与成功事件和最终磁盘状态
async def test_offline_replay_recovers_after_tool_error(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    outside_path = tmp_path / "outside.txt"
    provider = ScriptedProvider(
        [
            LlmResponse(
                stop_reason="tool_use",
                tool_calls=[
                    ToolCallBlock(
                        id="offline-write-outside",
                        name="write_file",
                        input={"path": str(outside_path), "content": "blocked"},
                    )
                ],
            ),
            LlmResponse(
                stop_reason="tool_use",
                tool_calls=[
                    ToolCallBlock(
                        id="offline-write-inside",
                        name="write_file",
                        input={"path": "recovered.txt", "content": "recovered"},
                    )
                ],
            ),
            LlmResponse(stop_reason="end_turn", text="recovered"),
        ]
    )
    loop, events = _loop_for_workspace(workspace, provider)
    context = ExecutionContext(run_id="offline-tool-recovery", goal="recover write", max_steps=5)

    await loop.run(context)

    event_types = [event.type for event in events]  # type: ignore[attr-defined]
    assert context.status == "success"
    assert not outside_path.exists()
    assert (workspace / "recovered.txt").read_text(encoding="utf-8") == "recovered"
    assert "tool.call_failed" in event_types
    assert "tool.call_finished" in event_types
    assert provider.evidence_metadata()["capability_score_eligible"] is False


# 功能：验证 Provider 超时后 AgentLoop 保留已完成工具副作用，下一 run 可离线恢复且不重放
# 设计：在写入完成后注入确定性 TimeoutError，再用独立响应序列结束新 run，比较文件内容确认恢复没有重复写入
async def test_offline_replay_provider_timeout_and_new_run_recovery(tmp_path: Path) -> None:
    failed_provider = ScriptedProvider(
        [
            LlmResponse(
                stop_reason="tool_use",
                tool_calls=[
                    ToolCallBlock(
                        id="offline-durable-write",
                        name="write_file",
                        input={"path": "durable.txt", "content": "once"},
                    )
                ],
            ),
            TimeoutError("deterministic offline provider timeout"),
        ]
    )
    failed_loop, _ = _loop_for_workspace(tmp_path, failed_provider)
    failed_context = ExecutionContext(
        run_id="offline-timeout", goal="write then timeout", max_steps=4
    )

    await failed_loop.run(failed_context)

    file_path = tmp_path / "durable.txt"
    assert failed_context.status == "failed"
    assert failed_context.reason == "llm_error"
    assert file_path.read_text(encoding="utf-8") == "once"
    recovery_provider = ScriptedProvider([LlmResponse(stop_reason="end_turn", text="continued")])
    recovery_loop, _ = _loop_for_workspace(tmp_path, recovery_provider)
    recovery_context = ExecutionContext(
        run_id="offline-next-run", goal="continue after timeout", max_steps=2
    )

    await recovery_loop.run(recovery_context)

    assert recovery_context.status == "success"
    assert file_path.read_text(encoding="utf-8") == "once"
    assert recovery_provider.evidence_metadata()["evaluation_mode"] == OFFLINE_REPLAY_LABEL
