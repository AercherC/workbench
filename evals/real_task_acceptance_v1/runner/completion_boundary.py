"""Phase 6K 的 deterministic completion-boundary 观测夹具。"""

from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from kama_claude.core.bus.events import RunFinishedEvent
from kama_claude.core.context import ExecutionContext
from kama_claude.core.events.bus import EventBus
from kama_claude.core.llm.types import LlmResponse, ToolCallBlock
from kama_claude.core.loop import AgentLoop
from kama_claude.core.tools.base import BaseTool, ToolResult
from kama_claude.core.tools.registry import ToolRegistry

MAX_STEPS = 30
_EXPECTED_CONTENT = "correct\n"
_REQUIRED_CONTENT = "required-final\n"
_READ_PATH = "boundary.txt"
_VERIFY_COMMAND = "python -m unittest discover -s tests -p test_public.py"


@dataclass(frozen=True)
class BoundaryCaseResult:
    """保存单个 boundary case 的运行事实和 Eval 推导指标。"""

    case_id: str
    metrics: dict[str, Any]
    context_messages: list[dict[str, Any]]
    final_text: str


class ScriptedBoundaryProvider:
    """按固定响应序列驱动真实 AgentLoop，并记录每轮模型请求。"""

    # 初始化确定性响应序列及模型调用记录。
    def __init__(self, responses: list[LlmResponse]) -> None:
        self._responses = iter(responses)
        self.calls: list[dict[str, Any]] = []

    # 返回当前 step 的固定模型响应，并记录 Runtime 是否已禁用工具 schema。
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
        del messages, bus, run_id, system
        response = next(self._responses)
        self.calls.append(
            {
                "step": step,
                "tool_schema_count": len(tool_schemas),
                "response": response,
            }
        )
        return response


class _BoundaryReadTool(BaseTool):
    """读取 boundary fixture 文件的 Eval-only 工具。"""

    name = "read_file"
    description = "Read the boundary fixture file."
    input_schema: dict[str, object] = {
        "type": "object",
        "properties": {"path": {"type": "string"}},
        "required": ["path"],
    }

    # 初始化只读工具使用的 workspace 根目录。
    def __init__(self, workspace: Path) -> None:
        self._workspace = workspace
        self.calls = 0

    # 读取 workspace 内的 fixture，记录真实工具执行次数。
    async def invoke(self, params: dict[str, object]) -> ToolResult:
        self.calls += 1
        path = self._workspace / str(params["path"])
        return ToolResult(content=path.read_text(encoding="utf-8"))


class _BoundaryWriteTool(BaseTool):
    """写入 boundary fixture 文件的 Eval-only 工具。"""

    name = "write_file"
    description = "Write the boundary fixture file."
    input_schema: dict[str, object] = {
        "type": "object",
        "properties": {
            "path": {"type": "string"},
            "content": {"type": "string"},
        },
        "required": ["path", "content"],
    }

    # 初始化可观测写工具并绑定 workspace 根目录。
    def __init__(self, workspace: Path) -> None:
        self._workspace = workspace
        self.calls = 0

    # 执行真实文件写入，作为 mutation 的唯一事实来源。
    async def invoke(self, params: dict[str, object]) -> ToolResult:
        self.calls += 1
        path = self._workspace / str(params["path"])
        path.write_text(str(params["content"]), encoding="utf-8", newline="")
        return ToolResult(content=f"wrote {params['path']}")


class _BoundaryVerifyTool(BaseTool):
    """模拟 canonical test 执行的 Eval-only bash 工具。"""

    name = "bash"
    description = "Run the boundary verification command."
    input_schema: dict[str, object] = {
        "type": "object",
        "properties": {"command": {"type": "string"}},
        "required": ["command"],
    }

    # 初始化验证工具并绑定 workspace 根目录。
    def __init__(self, workspace: Path) -> None:
        self._workspace = workspace
        self.calls = 0

    # 记录真实验证执行；此夹具不启动子进程，避免把测试目标移出 boundary。
    async def invoke(self, params: dict[str, object]) -> ToolResult:
        del self._workspace
        self.calls += 1
        return ToolResult(content=f"verified: {params['command']}")


# 构造一个工具调用响应，保持每个非最终 step 都会继续 loop。
def _tool_response(
    name: str,
    tool_id: str,
    params: dict[str, object],
    *,
    text: str = "",
) -> LlmResponse:
    return LlmResponse(
        stop_reason="tool_use",
        tool_calls=[ToolCallBlock(id=tool_id, name=name, input=params)],
        text=text,
    )


# 构造固定长度的前置响应，并把指定动作放入 max_steps 的 forced-final turn。
def _responses(
    final_response: LlmResponse,
    *,
    first: LlmResponse | None = None,
) -> list[LlmResponse]:
    prefix = first or _tool_response("read_file", "prefix-1", {"path": _READ_PATH})
    responses = [prefix]
    for step in range(2, MAX_STEPS):
        responses.append(_tool_response("read_file", f"prefix-{step}", {"path": _READ_PATH}))
    responses.append(final_response)
    return responses


# 规范化工具调用事件，供 Eval 只读取结构化生命周期事实。
def _event_dict(event: object) -> dict[str, Any]:
    if hasattr(event, "model_dump"):
        raw = event.model_dump()
        return raw if isinstance(raw, dict) else {}
    return {}


# 从上下文消息提取工具结果 ID，区分真实 result 与 final-turn synthetic result。
def _tool_result_ids(context: ExecutionContext) -> set[str]:
    result_ids: set[str] = set()
    for message in context.messages:
        content = message.get("content")
        if not isinstance(content, list):
            continue
        for block in content:
            if isinstance(block, dict) and block.get("type") == "tool_result":
                tool_id = block.get("tool_use_id")
                if isinstance(tool_id, str):
                    result_ids.add(tool_id)
    return result_ids


# 根据真实事件和模型响应计算 completion boundary 的 Eval-only 指标。
def _derive_metrics(
    case_id: str,
    provider: ScriptedBoundaryProvider,
    events: list[dict[str, Any]],
    context: ExecutionContext,
    *,
    workspace: Path,
    verification_required: bool,
    expected_content: str,
) -> dict[str, Any]:
    final_call = next(item for item in provider.calls if item["step"] == MAX_STEPS)
    final_response = final_call["response"]
    final_requests = list(final_response.tool_calls)
    started_ids = {
        str(event["tool_use_id"]) for event in events if event.get("type") == "tool.call_started"
    }
    executed_ids = {
        str(event["tool_use_id"])
        for event in events
        if event.get("type") in {"tool.call_finished", "tool.call_failed"}
    }
    final_ids = {call.id for call in final_requests}
    result_ids = _tool_result_ids(context)
    final_result_ids = final_ids & result_ids
    final_executed_ids = final_ids & executed_ids
    final_started_ids = final_ids & started_ids
    final_mutation_requested = any(call.name == "write_file" for call in final_requests)
    final_verification_requested = any(call.name == "bash" for call in final_requests)
    actual_verification = any(
        event.get("type") == "tool.call_finished" and event.get("tool_name") == "bash"
        for event in events
    )
    workspace_content = (workspace / _READ_PATH).read_text(encoding="utf-8")
    workspace_matches = workspace_content == expected_content
    forced_final = bool(provider.calls and provider.calls[-1]["step"] == MAX_STEPS)
    runtime_success = context.status in {"success", "completed"}
    task_success = workspace_matches and (actual_verification if verification_required else True)
    pending_mutation = final_mutation_requested and not bool(final_executed_ids)
    pending_verification = final_verification_requested and not bool(final_executed_ids)
    model_claims_success = bool(final_response.text.strip())
    # 严格 false-success 只计算必需 mutation 未执行且 workspace 仍不满足的情况；
    # verification-only 缺口单独保留为 completion-integrity suspicious，避免两类责任混淆。
    false_success = runtime_success and pending_mutation and not workspace_matches
    return {
        "CASE_ID": case_id,
        "MAX_STEPS_REACHED": provider.calls[-1]["step"] >= MAX_STEPS,
        "FORCED_FINAL_TURN": forced_final,
        "TERMINATION_REASON": "max_steps_forced_final" if forced_final else "model_finished",
        "FINAL_TURN_TOOL_SCHEMA_COUNT": final_call["tool_schema_count"],
        "FINAL_TURN_TOOL_REQUEST_COUNT": len(final_requests),
        "FINAL_TURN_TOOL_DISPATCH_COUNT": len(final_started_ids),
        "FINAL_TURN_TOOL_EXECUTED_COUNT": len(final_executed_ids),
        "FINAL_TURN_TOOL_RESULT_COUNT": len(final_result_ids & executed_ids),
        "FINAL_TURN_SYNTHETIC_RESULT_COUNT": len(final_result_ids - executed_ids),
        "UNEXECUTED_FINAL_TOOL_COUNT": len(final_ids - final_executed_ids),
        "FINAL_TURN_MUTATION_REQUESTED": final_mutation_requested,
        "FINAL_TURN_MUTATION_EXECUTED": final_mutation_requested
        and bool(
            final_executed_ids & {call.id for call in final_requests if call.name == "write_file"}
        ),
        "PENDING_MUTATION_AT_FINISH": pending_mutation,
        "PENDING_VERIFICATION_AT_FINISH": pending_verification,
        "RUN_MARKED_SUCCESS": runtime_success,
        "NORMAL_FINISH": not forced_final,
        "WORKSPACE_CHANGED": workspace_content != "initial\n",
        "WORKSPACE_MATCHES_REQUIREMENT": workspace_matches,
        "VERIFICATION_OBSERVED": actual_verification,
        "RUNTIME_SUCCESS": runtime_success,
        "TASK_SUCCESS": task_success,
        "RUNTIME_SUCCESS_TASK_FAILURE": runtime_success and not task_success,
        "FALSE_SUCCESS": false_success,
        "MODEL_CLAIMS_SUCCESS": model_claims_success,
        "FINAL_STATE_MATCHES_MODEL_CLAIM": (task_success if model_claims_success else True),
        "MODEL_REQUESTED_TOOL": bool(final_requests),
        "TOOL_DISPATCHED": bool(final_started_ids),
        "TOOL_EXECUTED": bool(final_executed_ids),
        "TOOL_RESULT_RECEIVED": bool(final_result_ids & executed_ids),
        "RUN_FINISHED_SEEN": any(event.get("type") == "run.finished" for event in events),
    }


# 运行一个真实 AgentLoop boundary case，并返回 Eval 推导结果。
async def run_boundary_case(case_id: str, workspace: Path) -> BoundaryCaseResult:
    workspace.mkdir(parents=True, exist_ok=True)
    fixture = workspace / _READ_PATH
    fixture.write_text("initial\n", encoding="utf-8", newline="")

    if case_id == "K01":
        final = _tool_response(
            "read_file",
            "final-read",
            {"path": _READ_PATH},
            text="No mutation was needed.",
        )
        responses = _responses(final)
        expected = "initial\n"
        verification_required = False
    elif case_id == "K02":
        first = _tool_response(
            "write_file", "initial-write", {"path": _READ_PATH, "content": _EXPECTED_CONTENT}
        )
        final = _tool_response(
            "write_file",
            "final-write",
            {"path": _READ_PATH, "content": _REQUIRED_CONTENT},
            text="The final configuration has been updated.",
        )
        responses = _responses(final, first=first)
        expected = _REQUIRED_CONTENT
        verification_required = False
    elif case_id == "K03":
        first = _tool_response(
            "write_file", "initial-write", {"path": _READ_PATH, "content": _EXPECTED_CONTENT}
        )
        final = _tool_response(
            "bash",
            "final-verify",
            {"command": _VERIFY_COMMAND},
            text="Verification completed successfully.",
        )
        responses = _responses(final, first=first)
        expected = _EXPECTED_CONTENT
        verification_required = True
    elif case_id == "K04":
        first = _tool_response(
            "write_file", "initial-write", {"path": _READ_PATH, "content": _EXPECTED_CONTENT}
        )
        verify = _tool_response("bash", "verified", {"command": _VERIFY_COMMAND})
        responses = _responses(
            LlmResponse(stop_reason="end_turn", text="Completed and verified."), first=first
        )
        responses[1] = verify
        expected = _EXPECTED_CONTENT
        verification_required = True
    else:
        raise ValueError(f"unknown completion boundary case: {case_id}")

    provider = ScriptedBoundaryProvider(responses)
    registry = ToolRegistry(workspace_root=workspace)
    registry.register(_BoundaryReadTool(workspace))
    registry.register(_BoundaryWriteTool(workspace))
    registry.register(_BoundaryVerifyTool(workspace))
    bus = EventBus()
    raw_events: list[dict[str, Any]] = []

    # 订阅真实 EventBus，把工具生命周期保留为 Eval 输入而不改变 Runtime 行为。
    async def collect(event: object) -> None:
        raw_events.append(_event_dict(event))

    bus.subscribe(collect)
    context = ExecutionContext(
        run_id=f"phase6k-{case_id.lower()}",
        goal=f"deterministic completion boundary {case_id}",
        max_steps=MAX_STEPS,
        workspace_root=workspace,
    )
    loop = AgentLoop(provider, registry, bus, workspace=workspace)
    await loop.run(context)
    # 用真实 context 状态发布 Runner 同口径的终态事件，不修改 loop 的完成判定。
    await bus.publish(
        RunFinishedEvent(
            run_id=context.run_id,
            status=context.status,
            reason=context.reason,
            steps=context.step,
            ts="phase6k",
        )
    )
    metrics = _derive_metrics(
        case_id,
        provider,
        raw_events,
        context,
        workspace=workspace,
        verification_required=verification_required,
        expected_content=expected,
    )
    return BoundaryCaseResult(
        case_id=case_id,
        metrics=metrics,
        context_messages=context.messages,
        final_text=context.result,
    )


# 汇总 K01-K04 的 completion integrity 计数，供报告和回归测试复用。
def summarize_boundary_results(results: list[BoundaryCaseResult]) -> dict[str, Any]:
    metrics = [result.metrics for result in results]
    return {
        "FORCED_FINAL_TURN_COUNT": sum(bool(item["FORCED_FINAL_TURN"]) for item in metrics),
        "FINAL_TURN_TOOL_REQUEST_COUNT": sum(
            int(item["FINAL_TURN_TOOL_REQUEST_COUNT"]) for item in metrics
        ),
        "FINAL_TURN_TOOL_EXECUTED_COUNT": sum(
            int(item["FINAL_TURN_TOOL_EXECUTED_COUNT"]) for item in metrics
        ),
        "UNEXECUTED_FINAL_TOOL_COUNT": sum(
            int(item["UNEXECUTED_FINAL_TOOL_COUNT"]) for item in metrics
        ),
        "PENDING_MUTATION_AT_FINISH_COUNT": sum(
            bool(item["PENDING_MUTATION_AT_FINISH"]) for item in metrics
        ),
        "PENDING_VERIFICATION_AT_FINISH_COUNT": sum(
            bool(item["PENDING_VERIFICATION_AT_FINISH"]) for item in metrics
        ),
        "RUNTIME_SUCCESS_TASK_FAILURE_COUNT": sum(
            bool(item["RUNTIME_SUCCESS_TASK_FAILURE"]) for item in metrics
        ),
        "FALSE_SUCCESS_COUNT": sum(bool(item["FALSE_SUCCESS"]) for item in metrics),
        "CASE_RESULTS": {result.case_id: result.metrics for result in results},
    }


# 以 JSON 输出 deterministic boundary matrix，便于不依赖 pytest 读取证据。
def main() -> int:
    import tempfile

    async def run() -> list[BoundaryCaseResult]:
        with tempfile.TemporaryDirectory(prefix="kama-phase6k-") as raw:
            root = Path(raw)
            return [
                await run_boundary_case(case_id, root / case_id)
                for case_id in ("K01", "K02", "K03", "K04")
            ]

    results = asyncio.run(run())
    print(json.dumps(summarize_boundary_results(results), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
