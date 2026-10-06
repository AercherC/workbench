"""
Trial 权限装配：把 case.yaml 的 permission_profile 变成真实 PermissionManager + 确定性 responder。

职责：连接 Eval 侧权限档案与 Agent 核心 PermissionManager（构造参数 + 公开 respond API），
不改动 Agent 核心。无 profile 时调用方保持 permission_manager=None（工具自动放行，原语义）。

架构位置：位于 Eval 执行支撑层，仅被 worker 使用。
主要流程：merge 策略默认值（auto_allow/auto_deny 改写工具默认决策）→ 构造真实
PermissionManager → 生成订阅 bus 的 responder：命中 permission.requested 事件后按
scripted 规则（首条命中优先）决定 allow/deny 并调用 manager.respond()。
"""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable
from typing import Any

from evals.kama_eval.schema import PermissionProfile
from kama_claude.core.bus.events import PermissionRequestedEvent
from kama_claude.core.permissions.manager import PermissionManager
from kama_claude.core.permissions.policy import DEFAULT_POLICIES, PermissionDecision, ToolPolicy

# 决策 → manager.respond 可识别的审批词（allow_once/deny_once 均不持久化、每次重新询问，
# 保证每条权限轨迹都会产生 permission.requested + granted/denied 事件，便于确定性断言）
_DECISION_RESPONSE = {"allow": "allow_once", "deny": "deny_once"}


def _merge_policies(profile: PermissionProfile) -> dict[str, ToolPolicy]:
    """在核心默认策略之上，把 auto_allow/auto_deny 工具改写为对应默认决策。"""
    policies = {
        name: ToolPolicy(
            default=p.default,
            allow_patterns=list(p.allow_patterns),
            deny_patterns=list(p.deny_patterns),
        )
        for name, p in DEFAULT_POLICIES.items()
    }
    for tool in profile.auto_allow:
        policies[tool] = ToolPolicy(default=PermissionDecision.ALLOW)
    for tool in profile.auto_deny:
        policies[tool] = ToolPolicy(default=PermissionDecision.DENY)
    return policies


def resolve_scripted(
    profile: PermissionProfile, tool_name: str, params: dict[str, Any]
) -> str | None:
    """按 scripted 规则首条命中返回 "allow"/"deny"；无命中返回 None（调用方给默认决策）。"""
    blob = json.dumps(params, ensure_ascii=False)
    for rule in profile.scripted:
        if rule.tool != tool_name:
            continue
        if rule.param_contains is not None and rule.param_contains not in blob:
            continue
        return rule.decision
    return None


def build_permission_setup(
    profile: PermissionProfile,
) -> tuple[PermissionManager, Callable[[Any], Awaitable[None]] | None]:
    """构造真实 PermissionManager 与挂在 EventBus 上的确定性 responder。

    返回 (manager, responder)：responder 为 None 表示无需脚本化应答（理论不发生）；
    调用方应把它 subscribe 到 worker 的 EventBus，使 permission.requested 事件同步决议。
    """
    manager = PermissionManager(policies=_merge_policies(profile))
    if not profile.scripted:
        # 只有 auto_allow/auto_deny：全部在策略层静态决议，不会进入 ASK 路径
        return manager, None

    async def _responder(event: Any) -> None:
        if not isinstance(event, PermissionRequestedEvent):
            return
        decision = resolve_scripted(profile, event.tool_name, dict(event.params or {}))
        if decision is None:
            # 无规则命中：默认放行，避免评测被未声明工具卡住
            decision = "allow"
        manager.respond(event.tool_use_id, _DECISION_RESPONSE[decision])

    return manager, _responder
