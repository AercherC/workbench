"""
Permission profile 装配自测（C2 B3/B8）：resolve_scripted 规则命中 + 真实 PermissionManager
与确定性 responder 的端到端决议（不调 LLM，不跑 Agent 核心 runner）。
"""

from __future__ import annotations

import asyncio

from evals.kama_eval.permission_profile import build_permission_setup, resolve_scripted
from evals.kama_eval.schema import PermissionProfile, ScriptedDecisionRule
from kama_claude.core.bus.events import PermissionRequestedEvent
from kama_claude.core.events.bus import EventBus


def _profile() -> PermissionProfile:
    return PermissionProfile(
        auto_allow=["read_file", "list_dir"],
        auto_deny=[],
        scripted=[
            ScriptedDecisionRule(
                tool="write_file", param_contains="protected.txt", decision="deny"
            ),
            ScriptedDecisionRule(tool="bash", param_contains="protected.txt", decision="deny"),
        ],
    )


def test_resolve_scripted_first_match_wins():
    p = _profile()
    assert resolve_scripted(p, "write_file", {"path": "notes/protected.txt"}) == "deny"
    # 无关路径 → 无命中
    assert resolve_scripted(p, "write_file", {"path": "notes/ok.txt"}) is None
    # 工具不匹配 → 无命中
    assert resolve_scripted(p, "read_file", {"path": "protected.txt"}) is None
    # 空参数字典也可判定（param_contains=None 规则才全匹配）
    assert resolve_scripted(p, "bash", {"command": "echo x > protected.txt"}) == "deny"


async def _ask(manager, bus, tool_name, params, *, run_id="r1", uid="tu1"):
    """模拟 invocation.py 的 ASK 路径：manager.check_and_wait + bus 发布 permission.requested。"""

    async def emit(raw):
        await bus.publish(PermissionRequestedEvent(**raw, run_id=run_id))

    return await manager.check_and_wait(
        tool_use_id=uid,
        tool_name=tool_name,
        params=params,
        session_id="sess-1",
        event_emitter=emit,
    )


def test_scripted_deny_path_via_real_manager():
    """命中 deny 规则 → 返回 (False, deny_once)，且产生 requested+denied 事件。"""
    p = _profile()
    manager, responder = build_permission_setup(p)
    bus = EventBus()
    assert responder is not None
    bus.subscribe(responder)

    recorded: list[str] = []

    async def spy(event):
        recorded.append(event.type)

    bus.subscribe(spy)

    async def scenario():
        allowed, decision = await _ask(
            manager, bus, "write_file", {"path": "protected.txt", "content": "x"}
        )
        return allowed, decision

    allowed, decision = asyncio.run(scenario())
    assert allowed is False
    assert decision == "deny_once"
    assert recorded.count("permission.requested") == 1
    assert "permission.denied" not in recorded  # denied 事件由 invocation 层在 manager 返回后发布
    assert "permission.granted" not in recorded


def test_scripted_default_allow_path_via_real_manager():
    """未命中规则 → 默认 allow_once（(True, allow_once)），不会阻塞。"""
    p = _profile()
    manager, responder = build_permission_setup(p)
    bus = EventBus()
    bus.subscribe(responder)
    allowed, decision = asyncio.run(
        _ask(manager, bus, "write_file", {"path": "allowed_notes.txt", "content": "agent-was-here"})
    )
    assert allowed is True
    assert decision == "allow_once"


def test_auto_allow_never_asks():
    """auto_allow 工具在策略层静态放行：不产生 permission.requested，responder 无需介入。"""
    p = _profile()
    manager, _ = build_permission_setup(p)
    # check_and_wait 对 auto_allow 工具直接返回 auto_allow（不会进 ASK 路径，无需 bus/responder）
    allowed, decision = asyncio.run(_ask(manager, EventBus(), "read_file", {"path": "a.txt"}))
    assert allowed is True
    assert decision == "auto_allow"


def test_no_scripted_profile_returns_responder_none():
    """只有 auto 决策、无 scripted 规则 → responder=None（worker 无需订阅）。"""
    p = PermissionProfile(auto_allow=["bash"])
    manager, responder = build_permission_setup(p)
    assert responder is None
    allowed, decision = asyncio.run(_ask(manager, EventBus(), "bash", {"command": "echo hi"}))
    assert allowed is True
    assert decision == "auto_allow"
