"""
spawn_agent 每 run 一次派发上限单元测试（P2 最小切口）。

职责：验证同一工具实例第二次派发被阻断（后台/前台两种路径皆然）、
调用形态错误不消耗配额、新实例（即新 run）各自拥有一次配额。
架构位置：位于测试层，不参与生产运行。
主要流程：用 end_turn 桩 provider 驱动真实 SpawnAgentTool，断言结果与阻断文案。
"""

from __future__ import annotations

from pathlib import Path

import pytest
from pydantic import ValidationError

from kama_claude.core.events.bus import EventBus
from kama_claude.core.llm.types import LlmResponse
from kama_claude.core.subagent.registry import BackgroundTaskRegistry
from kama_claude.core.subagent.tool import SpawnAgentTool

# --- stubs -------------------------------------------------------------------


class _EndTurnProvider:
    """每次 chat 返回一条 end_turn 响应，子代理单步即完成。"""

    def __init__(self, n: int) -> None:
        self._responses = iter([LlmResponse(stop_reason="end_turn", text="child done")] * n)

    async def chat(
        self,
        messages: list[dict[str, object]],
        tool_schemas: list[dict[str, object]],
        bus: EventBus,
        run_id: str,
        *,
        step: int = 0,
        system: str | None = None,
    ) -> LlmResponse:
        """返回预设 end_turn 响应，隔离真实网络调用。"""
        return next(self._responses)


# --- helpers -----------------------------------------------------------------


# 构造一个挂在 tmp 目录上的 SpawnAgentTool（workspace/runs 全部隔离）
def _tool(tmp_path: Path, provider: _EndTurnProvider) -> SpawnAgentTool:
    return SpawnAgentTool(
        provider=provider,
        parent_bus=EventBus(),
        parent_run_id="p1",
        permission_manager=None,
        max_steps=3,
        task_registry=BackgroundTaskRegistry(),
        runs_dir=tmp_path / "runs",
        session_id="",
        depth=0,
        model="",
        workspace=tmp_path,
    )


# 从后台派发的成功结果里解析子 run_id
def _run_id_of(result: str) -> str:
    marker = "run_id="
    start = result.index(marker) + len(marker)
    return result[start:].split()[0].rstrip(".")


# --- tests -------------------------------------------------------------------


# 功能：验证后台派发后同一实例的第二次 spawn 被阻断
# 设计：真实走完一次后台派发（等子任务结束）再调用，断言 is_error 与指引文案，
# 防止"重复派发静默成功"造成无限叠加
async def test_second_background_spawn_blocked(tmp_path: Path) -> None:
    tool = _tool(tmp_path, _EndTurnProvider(1))
    first = await tool.invoke({
        "description": "pong", "prompt": "Reply PONG.", "run_in_background": True,
    })
    assert not first.is_error
    run_id = _run_id_of(first.content)
    entry = tool._task_registry.get(run_id)
    assert entry is not None
    await entry[0]  # 等子代理任务结束，模拟真实时序
    second = await tool.invoke({"description": "pong2", "prompt": "Again."})
    assert second.is_error
    assert "only one sub-agent per run" in second.content


# 功能：验证前台派发（阻塞至子代理完成）同样消耗配额
# 设计：前台路径在子代理完成后返回结果，配额必须在派发点消耗而非完成点，
# 排除"前台失败可无限重派"的漏洞
async def test_second_foreground_spawn_blocked(tmp_path: Path) -> None:
    tool = _tool(tmp_path, _EndTurnProvider(1))
    first = await tool.invoke({"description": "task", "prompt": "Do it."})
    assert not first.is_error
    assert first.content == "child done"
    second = await tool.invoke({"description": "task2", "prompt": "Do it again."})
    assert second.is_error
    assert "only one sub-agent per run" in second.content


# 功能：验证参数形态错误不消耗唯一配额
# 设计：配额检查在 pydantic 校验之后——坏调用修正后仍可正常派发，不误伤
async def test_invalid_params_do_not_consume_quota(tmp_path: Path) -> None:
    tool = _tool(tmp_path, _EndTurnProvider(1))
    with pytest.raises(ValidationError):
        await tool.invoke({"description": "missing prompt"})
    ok = await tool.invoke({
        "description": "pong", "prompt": "Reply PONG.", "run_in_background": True,
    })
    assert not ok.is_error


# 功能：验证新实例（即新 run 的注册表装配）拥有独立配额
# 设计：上限是 run 级而非进程级——父 run 与子 run 各自一次，排除全局单例误实现
async def test_fresh_instance_has_own_quota(tmp_path: Path) -> None:
    for _ in range(2):
        tool = _tool(tmp_path, _EndTurnProvider(1))
        result = await tool.invoke({
            "description": "pong", "prompt": "Reply PONG.", "run_in_background": True,
        })
        assert not result.is_error
        entry = tool._task_registry.get(_run_id_of(result.content))
        assert entry is not None
        await entry[0]
