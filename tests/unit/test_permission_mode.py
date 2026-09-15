"""Ask / Full Access 两档权限模式的单元测试。"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import pytest

from kama_claude.core.config import KamaConfig, _apply_env, _apply_toml
from kama_claude.core.permissions.manager import PermissionManager
from kama_claude.core.permissions.policy import (
    PermissionDecision,
    PermissionMode,
    ToolPolicy,
    evaluate,
)


# 调用一次权限检查并返回决策和产生的权限事件
async def _check(
    manager: PermissionManager,
    tool_name: str = "bash",
    params: dict[str, Any] | None = None,
    session_id: str = "s1",
    tool_use_id: str = "t1",
) -> tuple[bool, str, list[dict[str, Any]]]:
    emitted: list[dict[str, Any]] = []

    async def _emit(raw: dict[str, Any]) -> None:
        emitted.append(raw)

    allowed, decision = await manager.check_and_wait(
        tool_use_id=tool_use_id,
        tool_name=tool_name,
        params=params if params is not None else {"command": "ls -la"},
        session_id=session_id,
        event_emitter=_emit,
    )
    return allowed, decision, emitted


# 功能：Full Access 允许普通命令，但 workspace 外 bash 仍进入审批路径
# 设计：先验证工作区内普通命令直通，再用短超时确认外部绝对路径产生唯一请求而非被静默放行。
async def test_full_access_keeps_outside_bash_in_ask_path() -> None:
    manager = PermissionManager(timeout_s=0.01)
    manager.set_mode("s1", PermissionMode.FULL_ACCESS)

    allowed, decision, emitted = await _check(manager)
    assert (allowed, decision, emitted) == (True, "full_access", [])

    allowed, decision, emitted = await _check(
        manager,
        params={"command": "cat /etc/hostname"},
        tool_use_id="t2",
    )
    assert (allowed, decision) == (False, "timeout")
    assert [event["type"] for event in emitted] == ["permission.requested"]


# 功能：Full Access 不能绕过基线危险命令和显式 deny_patterns
# 设计：用基线黑名单与自定义规则各覆盖一次，证明硬拒绝位于模式放行之前且不触发审批。
async def test_full_access_preserves_baseline_and_custom_denies() -> None:
    policies = {
        "bash": ToolPolicy(
            default=PermissionDecision.ASK,
            deny_patterns=[r"forbidden"],
        )
    }
    manager = PermissionManager(policies=policies)
    manager.set_mode("s1", PermissionMode.FULL_ACCESS)

    for command in ("rm -rf /", "echo forbidden"):
        allowed, decision, emitted = await _check(
            manager,
            params={"command": command},
            tool_use_id=command,
        )
        assert (allowed, decision, emitted) == (False, "policy", [])


# 功能：Ask 模式的默认 ASK 工具仍发出唯一 permission.requested 并等待回复
# 设计：timeout_s=0 保持无限等待，先断言任务未完成，再用 allow_once 结束同一 Future，避免测试依赖超时。
async def test_ask_mode_waits_for_once_response() -> None:
    manager = PermissionManager(timeout_s=0)
    emitted: list[dict[str, Any]] = []

    async def _emit(raw: dict[str, Any]) -> None:
        emitted.append(raw)

    task = asyncio.create_task(
        manager.check_and_wait(
            "ask-tool",
            "bash",
            {"command": "echo ok"},
            "s1",
            _emit,
        )
    )
    await asyncio.sleep(0)
    assert not task.done()
    assert [event["type"] for event in emitted] == ["permission.requested"]

    ack = manager.respond("ask-tool", "allow_once")
    assert ack.ok is True
    assert await task == (True, "allow_once")


# 功能：Full Access 与 Ask 只在 session 维度隔离，两个 session 同时调用结果不同
# 设计：共享同一 PermissionManager，A 显式设为 Full Access，B 保持默认 Ask 并验证 B 仍产生审批事件。
async def test_session_modes_are_isolated() -> None:
    manager = PermissionManager(timeout_s=0.05)
    manager.set_mode("session-a", PermissionMode.FULL_ACCESS)

    allowed_a, decision_a, events_a = await _check(
        manager, session_id="session-a", tool_use_id="a"
    )
    allowed_b, decision_b, events_b = await _check(
        manager, session_id="session-b", tool_use_id="b"
    )

    assert (allowed_a, decision_a, events_a) == (True, "full_access", [])
    assert (allowed_b, decision_b) == (False, "timeout")
    assert len(events_b) == 1


# 功能：切换 session 模式不批准已经存在的 pending，后续新调用才使用新模式
# 设计：先让 Ask 请求进入等待，再切 Full Access，断言原任务仍挂起；回复原请求后用新 tool_use 验证直通。
async def test_mode_switch_does_not_resolve_pending_request() -> None:
    manager = PermissionManager(timeout_s=0)
    emitted: list[dict[str, Any]] = []

    async def _emit(raw: dict[str, Any]) -> None:
        emitted.append(raw)

    pending = asyncio.create_task(
        manager.check_and_wait(
            "pending-a", "bash", {"command": "echo a"}, "session-a", _emit
        )
    )
    await asyncio.sleep(0)
    manager.set_mode("session-a", PermissionMode.FULL_ACCESS)
    await asyncio.sleep(0)
    assert not pending.done()
    assert manager.pending_requests("session-a")[0]["tool_use_id"] == "pending-a"

    manager.respond("pending-a", "allow_once")
    assert await pending == (True, "allow_once")
    allowed, decision, new_events = await _check(
        manager,
        session_id="session-a",
        tool_use_id="new-b",
    )
    assert (allowed, decision, new_events) == (True, "full_access", [])
    assert len(emitted) == 1


# 功能：policy.evaluate 按基线拒绝、显式 deny、模式、越界、allow_patterns、默认策略排序
# 设计：用最小 ToolPolicy 和 workspace 路径逐层锁定优先级，避免把状态管理行为混入纯策略测试。
def test_policy_priority_and_full_access() -> None:
    workspace = Path(".").resolve()
    policy = ToolPolicy(
        default=PermissionDecision.DENY,
        allow_patterns=[r"echo allowed"],
        deny_patterns=[r"echo blocked"],
    )

    assert evaluate("bash", {"command": "rm -rf /"}, policy, mode=PermissionMode.FULL_ACCESS) is PermissionDecision.DENY
    assert evaluate("bash", {"command": "echo blocked"}, policy, mode=PermissionMode.FULL_ACCESS) is PermissionDecision.DENY
    assert evaluate("bash", {"command": "echo normal"}, policy, mode=PermissionMode.FULL_ACCESS) is PermissionDecision.ALLOW
    assert evaluate("bash", {"command": "cat /etc/hostname"}, policy, workspace=workspace, cwd=workspace, mode=PermissionMode.FULL_ACCESS) is PermissionDecision.ASK
    assert evaluate("bash", {"command": "echo allowed"}, policy, mode=PermissionMode.ASK) is PermissionDecision.ALLOW
    assert evaluate("bash", {"command": "echo normal"}, policy, mode=PermissionMode.ASK) is PermissionDecision.DENY


# 功能：旧配置 auto 能兼容读取并规范化为 PermissionMode.FULL_ACCESS
# 设计：直接驱动 TOML 解析并检查日志告警，确保升级不会因旧值启动失败且业务层不再收到裸 auto。
def test_apply_toml_normalizes_deprecated_auto(caplog: pytest.LogCaptureFixture) -> None:
    config = KamaConfig()
    with caplog.at_level("WARNING"):
        _apply_toml(config, {"permission": {"mode": "auto", "timeout_s": 30}})
    assert config.permission.mode is PermissionMode.FULL_ACCESS
    assert config.permission.timeout_s == 30.0
    assert "deprecated" in caplog.text


# 功能：配置中的非法权限模式被拒绝，且 mode 不接受旧 sandbox 名称
# 设计：覆盖未知键、未知值和非字符串值，保证兼容范围精确收敛到 ask/full_access/auto。
def test_apply_toml_rejects_bad_permission_mode() -> None:
    with pytest.raises(SystemExit):
        _apply_toml(KamaConfig(), {"permission": {"mod": "auto"}})
    with pytest.raises(SystemExit):
        _apply_toml(KamaConfig(), {"permission": {"mode": "yolo"}})
    with pytest.raises(SystemExit):
        _apply_toml(KamaConfig(), {"permission": {"mode": True}})
    with pytest.raises(SystemExit):
        _apply_toml(KamaConfig(), {"permission": {"mode": "sandbox"}})


# 功能：环境变量中的旧 auto 也规范化为 Full Access，非法值仍硬失败
# 设计：沿用运行时环境覆盖入口验证升级兼容和错误边界，避免配置文件与环境变量产生不同语义。
def test_apply_env_permission_mode(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("KAMA_PERMISSION_MODE", "auto")
    config = KamaConfig()
    _apply_env(config)
    assert config.permission.mode is PermissionMode.FULL_ACCESS

    monkeypatch.setenv("KAMA_PERMISSION_MODE", "yolo")
    with pytest.raises(SystemExit):
        _apply_env(KamaConfig())


# 功能：PermissionManager 不允许无 session 的模式设置，默认模式始终是 ASK
# 设计：验证模式写入必须绑定具体 session，防止 IPC 或调用方重新引入 daemon 级全局 Full Access。
def test_manager_mode_validation() -> None:
    with pytest.raises(ValueError):
        PermissionManager().set_mode("", PermissionMode.FULL_ACCESS)
