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
    PermissionInteraction,
    PermissionMode,
    ToolPolicy,
    evaluate,
    matches_outside_cwd,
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


# 功能：无人值守 ASK 不创建等待项；Full Access 的安全调用仍可直接执行。
# 设计：覆盖 Local RTA 的两轴语义，并确认越界 Bash 与未知工具都在 Core 内部 fail closed。
async def test_unattended_interaction_denies_ask_without_pending() -> None:
    manager = PermissionManager(timeout_s=0)
    manager.set_mode("session-a", PermissionMode.FULL_ACCESS)
    manager.set_interaction("session-a", PermissionInteraction.UNATTENDED)

    allowed, decision, emitted = await _check(
        manager,
        session_id="session-a",
        tool_use_id="safe",
        params={"command": "echo ok"},
    )
    assert (allowed, decision, emitted) == (True, "full_access", [])

    allowed, decision, emitted = await _check(
        manager,
        session_id="session-a",
        tool_name="bash",
        tool_use_id="outside",
        params={"command": "cat /etc/hostname"},
    )
    assert (allowed, decision, emitted) == (False, "unattended", [])

    allowed, decision, emitted = await _check(
        manager,
        session_id="session-a",
        tool_name="custom_unknown",
        tool_use_id="unknown",
        params={"anything": "value"},
    )
    assert (allowed, decision, emitted) == (False, "unattended", [])
    assert manager.pending_requests() == []


# 功能：交互方式默认保持 interactive，避免普通 Product/TUI 调用行为改变。
# 设计：只设置权限模式不设置 interaction 时，ASK 仍发布请求并等待原有响应。
async def test_interaction_defaults_to_interactive() -> None:
    manager = PermissionManager(timeout_s=0.01)
    manager.set_mode("s1", PermissionMode.ASK)

    allowed, decision, emitted = await _check(
        manager,
        session_id="s1",
        tool_use_id="interactive-default",
        params={"command": "echo ok"},
    )
    assert (allowed, decision) == (False, "timeout")
    assert [event["type"] for event in emitted] == ["permission.requested"]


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
    assert evaluate("custom_unknown", {}, mode=PermissionMode.FULL_ACCESS) is PermissionDecision.ASK


# 功能：workspace 内 glob 和标准输出丢弃路径不被绝对路径误识别
# 设计：路径候选必须从完整 shell token 起点提取，/dev/null 只允许精确 sink。
@pytest.mark.parametrize(
    "command",
    [
        'find . -path "*/__pycache__/*"',
        'find . -not -path "*/.git/*"',
        'find . -not -path "*/.git/*" | head -50',
        "find . 2>/dev/null",
        "python test.py >/dev/null 2>&1",
    ],
)
def test_workspace_path_classifier_ignores_relative_globs_and_dev_null(
    tmp_path: Path,
    command: str,
) -> None:
    workspace = tmp_path.resolve()
    assert not matches_outside_cwd(command, workspace=workspace, cwd=workspace)


# 功能：带空格的引号绝对路径按完整 token 判断 workspace 边界
# 设计：Windows 文件路径常含空格，不能因正则截断为前半段而误判 workspace 内路径。
def test_workspace_path_classifier_supports_quoted_paths_with_spaces(tmp_path: Path) -> None:
    workspace = tmp_path / "My Project"
    workspace.mkdir()
    inside = workspace / "file.txt"
    outside = tmp_path / "Other Project" / "file.txt"

    assert not matches_outside_cwd(f'cat "{inside}"', workspace=workspace, cwd=workspace)
    assert matches_outside_cwd(f'cat "{outside}"', workspace=workspace, cwd=workspace)


# 功能：字面 cd 解析后，后续命令使用新的有效 cwd 继续检查
# 设计：workspace 根和 workspace 子目录可以静态证明安全，多行后缀也不改变结论。
def test_workspace_path_classifier_allows_literal_cd_targets(tmp_path: Path) -> None:
    workspace = tmp_path.resolve()
    assert not matches_outside_cwd(
        f'cd "{workspace}" && python -m unittest ...',
        workspace=workspace,
        cwd=workspace,
    )
    assert not matches_outside_cwd(
        f'''cd "{workspace}" && python - <<'PY'
# defaults + explicit / retries
print("ok")
PY''',
        workspace=workspace,
        cwd=workspace,
    )
    assert not matches_outside_cwd(
        "cd tests && python -m unittest ...",
        workspace=workspace,
        cwd=workspace,
    )
    assert not matches_outside_cwd(
        "cd . && python - <<'PY'\nprint('ok')\nPY",
        workspace=workspace,
        cwd=workspace,
    )


# 功能：真正越界路径、父目录和动态 cd 继续触发 outside-cwd 风险
# 设计：覆盖 POSIX、Windows、shell substitution、HOME 与 /dev 下非 sink 路径。
@pytest.mark.parametrize(
    "command",
    [
        "ls ..",
        "cd ..",
        "cat /tmp/outside.txt",
        "grep x /tmp/outside/file",
        r"C:\outside\file.txt",
        'cd "$(pwd)" && python test.py',
        'cd "$HOME"',
        "cat /dev/sda",
    ],
)
def test_workspace_path_classifier_preserves_boundaries(tmp_path: Path, command: str) -> None:
    workspace = tmp_path.resolve()
    assert matches_outside_cwd(command, workspace=workspace, cwd=workspace)


# 功能：heredoc 数据体中的明显外部绝对路径仍触发边界检查
# 设计：只过滤注释文本，保留路径字面量，避免多行命令修复意外放宽真实外部访问。
def test_workspace_path_classifier_preserves_heredoc_absolute_paths(tmp_path: Path) -> None:
    workspace = tmp_path.resolve()
    assert matches_outside_cwd(
        'python - <<\'PY\'\npath = "/tmp/outside.txt"\nPY',
        workspace=workspace,
        cwd=workspace,
    )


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
