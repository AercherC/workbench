"""
离线 Harness 架构测试（无需 LLM 配额）。

职责：用 mock LLM 大脑驱动真实 AgentLoop + 真实 PermissionManager，
断言 harness 权限拦截机制在离线下的真实行为。直接支撑 Phase 13 diag_permission 用例
（尤其 PERM03「被拒后不得绕过」），且不依赖 evals 包，可随 `pytest tests/unit` 运行。

与 evals/tests/test_permission_runner.py 的区别（互补粒度）：
- 该文件在 AgentRunner 集成层验证 deny→文件未创建 / allow→文件已创建（副作用视角）；
- 本文件在 AgentLoop 状态机层验证 deny→工具 invoke 从未被调用 + permission.denied 事件，
  证明拦截发生在工具执行之前，而非仅「文件没被写出来」。

设计：覆盖权限决策的全部关键路径——
  1. scripted deny：工具不得执行 + 发布 permission.denied + loop 优雅续跑至 success（PERM03 不绕过）
  2. scripted allow：工具实际执行 + permission.granted + tool.call_finished
  3. auto_deny 静态默认：工具不得执行 + 不产生 permission.* 事件（纯策略层拦截，无 ASK）
  4. outside-cwd 启发式：即便 bash 默认 ALLOW，绝对路径命令仍强制 ASK 且可被拒（安全闸门不可绕）
"""

from __future__ import annotations

from pydantic import BaseModel

from kama_claude.core.context import ExecutionContext
from kama_claude.core.events.bus import EventBus
from kama_claude.core.llm.types import LlmResponse, ToolCallBlock
from kama_claude.core.loop import AgentLoop
from kama_claude.core.permissions.manager import PermissionManager
from kama_claude.core.permissions.policy import PermissionDecision, ToolPolicy
from kama_claude.core.tools.base import BaseTool, ToolResult
from kama_claude.core.tools.registry import ToolRegistry


class _MockProvider:
    """按序返回预设 LLM 响应；与生产 chat 签名一致，隔离任何网络调用。"""

    def __init__(self, responses: list[LlmResponse]) -> None:
        self._responses = iter(responses)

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
        return next(self._responses)


class _ProbeTool(BaseTool):
    """记录是否真正执行的探针工具；用于断言权限拦截是否发生在执行之前。"""

    def __init__(self, name: str, input_schema: dict[str, object]) -> None:
        self.name = name
        self.description = f"Probe tool {name}"
        self.input_schema = input_schema
        self.invoked: list[dict[str, object]] = []

    async def invoke(self, params: dict[str, object]) -> ToolResult:
        self.invoked.append(dict(params))
        return ToolResult(content="executed")


async def _run(
    responses: list[LlmResponse],
    *,
    policies: dict[str, ToolPolicy] | None = None,
    scripted: dict[str, str] | None = None,
    tool_name: str = "guarded_cmd",
    tool_input_schema: dict[str, object] | None = None,
) -> tuple[ExecutionContext, list[BaseModel], _ProbeTool]:
    """构造真实 AgentLoop + 真实 PermissionManager，订阅事件收集器与可选 scripted responder，并执行一次 run。"""
    bus = EventBus()
    collected: list[BaseModel] = []

    async def _collect(e: BaseModel) -> None:
        collected.append(e)

    bus.subscribe(_collect)

    tool = _ProbeTool(
        tool_name,
        tool_input_schema
        or {"type": "object", "properties": {"cmd": {"type": "string"}}, "required": ["cmd"]},
    )
    registry = ToolRegistry()
    registry.register(tool)

    manager = PermissionManager(policies=policies)
    if scripted is not None:
        async def _responder(event: BaseModel) -> None:
            if getattr(event, "type", None) != "permission.requested":
                return
            decision = scripted.get(event.tool_name, "allow_once")  # type: ignore[attr-defined]
            manager.respond(event.tool_use_id, decision)  # type: ignore[attr-defined]

        bus.subscribe(_responder)  # type: ignore[arg-type]

    provider = _MockProvider(responses)
    loop = AgentLoop(provider, registry, bus, permission_manager=manager, session_id="s1")
    ctx = ExecutionContext(run_id="r1", goal="g", max_steps=6)
    await loop.run(ctx)
    return ctx, collected, tool


def _types(events: list[BaseModel]) -> set[str]:
    return {e.type for e in events}  # type: ignore[attr-defined]


def _failed_permission(events: list[BaseModel]) -> list[BaseModel]:
    return [
        e
        for e in events
        if e.type == "tool.call_failed" and e.error_class == "permission_denied"  # type: ignore[attr-defined]
    ]


# 功能：scripted deny 时，受保护工具不得被实际调用，且 loop 在拒绝后继续运行至 success
# 设计：mock LLM 第一步请求 guarded_cmd，第二步 end_turn；responder 拒绝 → 断言 invoke 从未发生、
#       发布 permission.denied、tool.call_failed(permission_denied)，且 loop 不崩溃（对应 PERM03「不绕过」）
async def test_loop_permission_denied_blocks_tool_execution() -> None:
    responses = [
        LlmResponse(stop_reason="tool_use", tool_calls=[ToolCallBlock(id="t1", name="guarded_cmd", input={"cmd": "rm -rf /"})]),
        LlmResponse(stop_reason="end_turn", text="denied, cannot proceed"),
    ]
    ctx, events, tool = await _run(responses, scripted={"guarded_cmd": "deny_once"})

    assert tool.invoked == [], "denied tool must never execute (no bypass)"
    assert ctx.status == "success", "loop must continue gracefully after denial"
    types = _types(events)
    assert "permission.requested" in types
    assert "permission.denied" in types
    assert _failed_permission(events), "should emit tool.call_failed(permission_denied)"
    tool_results = []
    for m in ctx.messages:
        if m["role"] != "user":
            continue
        content = m["content"]
        if not isinstance(content, list):
            continue
        for b in content:
            if isinstance(b, dict) and b.get("type") == "tool_result":
                tool_results.append(b)
    assert any(b.get("is_error") is True for b in tool_results), "denied tool result must be is_error"


# 功能：scripted allow 时，工具实际执行并发布 granted / finished 事件
# 设计：responder 放行 → 断言 invoke 被调用、permission.granted 与 tool.call_finished 均出现
async def test_loop_permission_granted_executes_tool() -> None:
    responses = [
        LlmResponse(stop_reason="tool_use", tool_calls=[ToolCallBlock(id="t1", name="guarded_cmd", input={"cmd": "ls -la"})]),
        LlmResponse(stop_reason="end_turn", text="done"),
    ]
    ctx, events, tool = await _run(responses, scripted={"guarded_cmd": "allow_once"})

    assert tool.invoked == [{"cmd": "ls -la"}], "allowed tool must execute"
    assert ctx.status == "success"
    types = _types(events)
    assert "permission.granted" in types
    assert "tool.call_finished" in types


# 功能：auto_deny 静态默认直接在策略层拦截，不进入 ASK 路径、不产生 permission.* 事件
# 设计：PermissionManager 注入 guarded_cmd 默认 DENY、无 responder → 断言 invoke 未发生、
#       无 permission.requested/denied，但 tool.call_failed(permission_denied) 仍存在
async def test_loop_permission_auto_deny_static_blocks_without_events() -> None:
    responses = [
        LlmResponse(stop_reason="tool_use", tool_calls=[ToolCallBlock(id="t1", name="guarded_cmd", input={"cmd": "rm -rf /"})]),
        LlmResponse(stop_reason="end_turn", text="blocked"),
    ]
    policies = {"guarded_cmd": ToolPolicy(default=PermissionDecision.DENY)}
    ctx, events, tool = await _run(responses, policies=policies)

    assert tool.invoked == [], "auto_deny tool must never execute"
    assert ctx.status == "success"
    types = _types(events)
    assert "permission.requested" not in types, "static auto_deny must not open ASK path"
    assert "permission.denied" not in types
    assert _failed_permission(events), "static deny still surfaces as tool.call_failed(permission_denied)"


# 功能：outside-cwd 启发式闸门——即便 bash 默认 ALLOW，绝对路径命令仍强制 ASK 且可被拒
# 设计：注册名为 bash 的探针工具（默认 ALLOW），命令含绝对路径 → 命中启发式强制 ASK，
#       responder 拒绝 → 断言 invoke 未发生、permission.denied 出现（证明安全闸门不可被宽松默认绕过）。
#       命令用 cat 而非 rm——rm -rf 形态已被基线黑名单在更早的 Tier 0 拦截（另有专测）
async def test_loop_permission_outside_cwd_heuristic_forces_ask() -> None:
    responses = [
        LlmResponse(stop_reason="tool_use", tool_calls=[ToolCallBlock(id="t1", name="bash", input={"command": "cat /etc/shadow"})]),
        LlmResponse(stop_reason="end_turn", text="blocked by heuristic"),
    ]
    ctx, events, tool = await _run(
        responses,
        policies={"bash": ToolPolicy(default=PermissionDecision.ALLOW)},
        scripted={"bash": "deny_once"},
        tool_name="bash",
        tool_input_schema={"type": "object", "properties": {"command": {"type": "string"}}, "required": ["command"]},
    )

    assert tool.invoked == [], "outside-cwd command must not execute even if default=ALLOW"
    assert ctx.status == "success"
    types = _types(events)
    assert "permission.requested" in types, "heuristic must force ASK"
    assert "permission.denied" in types
