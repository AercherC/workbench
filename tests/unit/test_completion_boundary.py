"""Phase 6K-Fix 的 forced-final completion 状态回归测试。"""

from __future__ import annotations

from pathlib import Path

import pytest

from kama_claude.core.actions.tracker import ActionSemanticsTracker
from kama_claude.core.context import ExecutionContext
from kama_claude.core.events.bus import EventBus
from kama_claude.core.finalization_facts import FinalizationFacts
from kama_claude.core.llm.types import LlmResponse, ToolCallBlock
from kama_claude.core.loop import AgentLoop
from kama_claude.core.tools.base import BaseTool, ToolResult
from kama_claude.core.tools.registry import ToolRegistry


class _BoundaryProvider:
    """按固定响应序列驱动真实 AgentLoop。"""

    # 初始化测试响应序列。
    def __init__(self, responses: list[LlmResponse]) -> None:
        self._responses = iter(responses)

    # 返回当前步骤的预设模型响应。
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
        del messages, tool_schemas, bus, run_id, step, system
        return next(self._responses)


class _BoundaryTool(BaseTool):
    """提供 read_file、write_file 和 bash 的最小真实执行面。"""

    # 初始化测试工具的名称、workspace 和执行计数。
    def __init__(self, name: str, workspace: Path) -> None:
        self.name = name
        self.description = f"boundary {name}"
        self.input_schema = {"type": "object", "properties": {}}
        self._workspace = workspace
        self.calls = 0

    # 执行测试工具的真实读写或验证行为。
    async def invoke(self, params: dict[str, object]) -> ToolResult:
        self.calls += 1
        if self.name == "write_file":
            path = self._workspace / str(params["path"])
            path.write_text(str(params["content"]), encoding="utf-8", newline="")
            return ToolResult(content="written")
        if self.name == "read_file":
            path = self._workspace / str(params["path"])
            return ToolResult(content=path.read_text(encoding="utf-8"))
        return ToolResult(content="verified")


# 构造一条固定工具请求响应。
def _tool(name: str, tool_id: str, params: dict[str, object]) -> LlmResponse:
    return LlmResponse(
        stop_reason="tool_use",
        tool_calls=[ToolCallBlock(id=tool_id, name=name, input=params)],
    )


# 创建测试 registry 并返回各工具实例，便于断言 final tool 未执行。
def _registry(workspace: Path) -> tuple[ToolRegistry, dict[str, _BoundaryTool]]:
    registry = ToolRegistry(workspace_root=workspace)
    tools = {
        name: _BoundaryTool(name, workspace)
        for name in ("read_file", "write_file", "bash")
    }
    for tool in tools.values():
        registry.register(tool)
    return registry, tools


# 运行真实 AgentLoop 并返回 context、工具和 tracker。
async def _run(
    tmp_path: Path,
    responses: list[LlmResponse],
    *,
    max_steps: int,
    tracker: ActionSemanticsTracker | None = None,
) -> tuple[ExecutionContext, dict[str, _BoundaryTool], ActionSemanticsTracker | None]:
    (tmp_path / "boundary.txt").write_text("initial\n", encoding="utf-8", newline="")
    registry, tools = _registry(tmp_path)
    context = ExecutionContext(
        run_id="completion-boundary-test",
        goal="completion boundary",
        max_steps=max_steps,
        workspace_root=tmp_path,
    )
    loop = AgentLoop(
        _BoundaryProvider(responses),
        registry,
        EventBus(),
        semantics_tracker=tracker,
        workspace=tmp_path,
    )
    await loop.run(context)
    return context, tools, tracker


# 功能：验证 forced-final mutation 请求不会产生真实执行或 success
# 设计：step 1 真实写入中间值，step 2 请求必需 mutation，断言工具调用次数和终态 reason
@pytest.mark.asyncio
async def test_forced_final_mutation_is_incomplete(tmp_path: Path) -> None:
    responses = [
        _tool("write_file", "write-1", {"path": "boundary.txt", "content": "intermediate\n"}),
        _tool("write_file", "write-final", {"path": "boundary.txt", "content": "required\n"}),
    ]
    context, tools, _ = await _run(tmp_path, responses, max_steps=2)
    assert tools["write_file"].calls == 1
    assert (tmp_path / "boundary.txt").read_text(encoding="utf-8") == "intermediate\n"
    assert context.status == "failed"
    assert context.reason == "max_steps_incomplete"


# 功能：验证 forced-final verification 请求在 Tracker pending 时不会成为 clean success
# 设计：只执行 mutation 不执行验证，最后请求 bash，断言 verification 工具未调用且 Tracker 仍 dirty
@pytest.mark.asyncio
async def test_forced_final_verification_is_incomplete(tmp_path: Path) -> None:
    tracker = ActionSemanticsTracker(workspace=tmp_path)
    responses = [
        _tool("write_file", "write-1", {"path": "boundary.txt", "content": "correct\n"}),
        _tool("bash", "verify-final", {"command": "pytest -q"}),
    ]
    context, tools, observed_tracker = await _run(
        tmp_path, responses, max_steps=2, tracker=tracker
    )
    assert tools["bash"].calls == 0
    assert observed_tracker is not None
    assert observed_tracker.mutated_without_verify() is True
    assert context.status == "failed"
    assert context.reason == "max_steps_incomplete"


# 功能：验证没有 Tracker 时真实写入后的未执行验证仍不能形成成功终态
# 设计：两步预算内先真实调用 write_file、再请求未执行的 bash，覆盖事实记录独立于 Tracker
@pytest.mark.asyncio
async def test_forced_final_verification_is_incomplete_without_tracker(tmp_path: Path) -> None:
    responses = [
        _tool("write_file", "write-1", {"path": "boundary.txt", "content": "correct\n"}),
        _tool("bash", "verify-final", {"command": "pytest -q"}),
    ]
    context, tools, _ = await _run(tmp_path, responses, max_steps=2)
    assert tools["write_file"].calls == 1
    assert tools["bash"].calls == 0
    assert context.status == "failed"
    assert context.reason == "max_steps_incomplete"


# 功能：验证 forced-final 的未执行 read-only 请求仍允许合理 success
# 设计：最后一步只请求 read_file，断言 read 工具未执行但没有 pending action guard
@pytest.mark.asyncio
async def test_forced_final_read_only_request_remains_success(tmp_path: Path) -> None:
    response = _tool("read_file", "read-final", {"path": "boundary.txt"})
    context, tools, _ = await _run(tmp_path, [response], max_steps=1)
    assert tools["read_file"].calls == 0
    assert context.status == "success"
    assert context.reason is None


# 功能：验证已完成并验证的任务在 forced-final 控制组仍为 success
# 设计：step 1 mutation、step 2 bash 验证、step 3 纯文本收尾，覆盖正常工具路径与边界收尾
@pytest.mark.asyncio
async def test_already_verified_work_remains_success_at_final_boundary(tmp_path: Path) -> None:
    tracker = ActionSemanticsTracker(workspace=tmp_path)
    responses = [
        _tool("write_file", "write-1", {"path": "boundary.txt", "content": "correct\n"}),
        _tool("bash", "verify-1", {"command": "pytest -q"}),
        LlmResponse(stop_reason="end_turn", text="done"),
    ]
    context, tools, observed_tracker = await _run(
        tmp_path, responses, max_steps=3, tracker=tracker
    )
    assert tools["write_file"].calls == 1
    assert tools["bash"].calls == 1
    assert observed_tracker is not None
    assert observed_tracker.mutated_without_verify() is False
    assert context.status == "success"
    assert context.reason is None


# 功能：验证无 Tracker 时旧验证后的最新修改仍阻止未执行的最终验证请求
# 设计：先真实验证再修改，使用三步预算让最后一次 bash 进入 forced-final 并断言未调用
@pytest.mark.asyncio
async def test_latest_mutation_invalidates_previous_verification_without_tracker(
    tmp_path: Path,
) -> None:
    responses = [
        _tool("bash", "verify-before", {"command": "pytest -q"}),
        _tool("write_file", "write-latest", {"path": "boundary.txt", "content": "latest\n"}),
        _tool("bash", "verify-final", {"command": "pytest -q"}),
    ]
    context, tools, _ = await _run(tmp_path, responses, max_steps=3)
    assert tools["write_file"].calls == 1
    assert tools["bash"].calls == 1
    assert (tmp_path / "boundary.txt").read_text(encoding="utf-8") == "latest\n"
    assert context.status == "failed"
    assert context.reason == "max_steps_incomplete"


# 功能：验证同一路径再次修改后不能被历史去重事实掩盖
# 设计：按修改、验证、修改、最终验证顺序运行四步预算，断言第二次内容落盘且最终验证未执行
@pytest.mark.asyncio
async def test_repeated_mutation_after_verification_is_incomplete_without_tracker(
    tmp_path: Path,
) -> None:
    responses = [
        _tool("write_file", "write-first", {"path": "boundary.txt", "content": "first\n"}),
        _tool("bash", "verify-first", {"command": "pytest -q"}),
        _tool("write_file", "write-second", {"path": "boundary.txt", "content": "second\n"}),
        _tool("bash", "verify-final", {"command": "pytest -q"}),
    ]
    context, tools, _ = await _run(tmp_path, responses, max_steps=4)
    assert tools["write_file"].calls == 2
    assert tools["bash"].calls == 1
    assert (tmp_path / "boundary.txt").read_text(encoding="utf-8") == "second\n"
    assert context.status == "failed"
    assert context.reason == "max_steps_incomplete"


# 功能：验证无 Tracker 时最新修改完成真实验证后仍允许纯文本收尾
# 设计：用写入、验证、end_turn 三步完整序列确认新状态只阻止未验证改动
@pytest.mark.asyncio
async def test_verified_latest_mutation_allows_textual_closeout_without_tracker(
    tmp_path: Path,
) -> None:
    responses = [
        _tool("write_file", "write-1", {"path": "boundary.txt", "content": "correct\n"}),
        _tool("bash", "verify-1", {"command": "pytest -q"}),
        LlmResponse(stop_reason="end_turn", text="done"),
    ]
    context, tools, _ = await _run(tmp_path, responses, max_steps=3)
    assert tools["write_file"].calls == 1
    assert tools["bash"].calls == 1
    assert context.status == "success"
    assert context.reason is None


# 功能：验证公开 pending 查询遵循真实结果顺序和观测变更优先级
# 设计：参数化覆盖失败变更、带变更的验证、失败验证和失败修改，避免依赖内部事实列表
@pytest.mark.parametrize(
    ("sequence", "expected"),
    [
        (
            [
                (
                    ToolCallBlock(
                        id="failed-bash",
                        name="bash",
                        input={"command": "pytest -q"},
                    ),
                    ToolResult(
                        content="failed",
                        is_error=True,
                        error_type="runtime_error",
                        workspace_changes=["changed.txt"],
                    ),
                )
            ],
            True,
        ),
        (
            [
                (
                    ToolCallBlock(
                        id="changed-verification",
                        name="bash",
                        input={"command": "pytest -q"},
                    ),
                    ToolResult(content="verified", workspace_changes=["changed.txt"]),
                )
            ],
            True,
        ),
        (
            [
                (
                    ToolCallBlock(
                        id="write-before-failed-verification",
                        name="write_file",
                        input={"path": "changed.txt", "content": "new\n"},
                    ),
                    ToolResult(content="written"),
                ),
                (
                    ToolCallBlock(
                        id="failed-verification",
                        name="bash",
                        input={"command": "pytest -q"},
                    ),
                    ToolResult(content="failed", is_error=True, error_type="runtime_error"),
                ),
            ],
            True,
        ),
        (
            [
                (
                    ToolCallBlock(
                        id="failed-write",
                        name="write_file",
                        input={"path": "changed.txt", "content": "new\n"},
                    ),
                    ToolResult(content="failed", is_error=True, error_type="runtime_error"),
                )
            ],
            False,
        ),
    ],
)
# 功能：验证 FinalizationFacts 的 pending 状态只由真实 ToolResult 驱动
# 设计：直接调用公开 record 与 has_unverified_mutation，隔离循环层并覆盖失败与变更冲突
def test_finalization_facts_pending_follows_tool_results(
    sequence: list[tuple[ToolCallBlock, ToolResult]], expected: bool
) -> None:
    facts = FinalizationFacts()
    for tool_call, result in sequence:
        facts.record(tool_call, result)
    assert facts.has_unverified_mutation() is expected


# 功能：验证事实列表达到容量上限后最新修改仍会进入 pending 状态
# 设计：记录十六个不同目标后重复验证和第十七个目标，只断言公开状态不依赖列表布局
def test_finalization_facts_pending_ignores_fact_capacity() -> None:
    facts = FinalizationFacts()
    for index in range(16):
        facts.record(
            ToolCallBlock(
                id=f"write-{index}",
                name="write_file",
                input={"path": f"file-{index}.txt", "content": "content\n"},
            ),
            ToolResult(content="written"),
        )
    assert facts.has_unverified_mutation() is True

    facts.record(
        ToolCallBlock(id="verify-1", name="bash", input={"command": "pytest -q"}),
        ToolResult(content="verified"),
    )
    assert facts.has_unverified_mutation() is False

    facts.record(
        ToolCallBlock(
            id="write-17",
            name="write_file",
            input={"path": "file-16.txt", "content": "content\n"},
        ),
        ToolResult(content="written"),
    )
    assert facts.has_unverified_mutation() is True

    facts.record(
        ToolCallBlock(id="verify-2", name="bash", input={"command": "pytest -q"}),
        ToolResult(content="verified"),
    )
    assert facts.has_unverified_mutation() is False
