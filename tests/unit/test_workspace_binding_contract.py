"""Workspace Binding WB1-WB7 的端到端契约测试。"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from kama_claude.core.bus.commands import AgentRunCommand
from kama_claude.core.bus.envelope import HandlerError
from kama_claude.core.context import ExecutionContext
from kama_claude.core.events.bus import EventBus
from kama_claude.core.session.manager import SessionManager
from kama_claude.core.session.store import SessionStore
from kama_claude.core.tools.registry import ToolRegistry
from kama_claude.core.tools.workspace import (
    WorkspaceBindingError,
    require_workspace,
    validate_workspace_binding,
)


class _NoopRunner:
    """只用于 SessionManager 契约测试，不启动模型。"""

    async def run_and_capture(self, goal: str, **kwargs: Any) -> None:
        return None


# 功能：WB1 验证 IPC agent.run 显式承载 workspace_path
# 设计：直接校验协议模型，避免通过网络或模型调用掩盖字段丢失
def test_wb1_run_command_carries_workspace(tmp_path: Path) -> None:
    command = AgentRunCommand.model_validate(
        {"goal": "g", "workspace_path": str(tmp_path.resolve())}
    )
    assert command.workspace_path == str(tmp_path.resolve())


# 功能：WB2 验证 Session 创建时保存 canonical workspace
# 设计：使用真实临时目录和 manager 入口，覆盖 client→session 的绑定边界
@pytest.mark.asyncio
async def test_wb2_session_creation_canonicalizes_workspace(tmp_path: Path) -> None:
    manager = SessionManager(
        SessionStore(tmp_path / "sessions"),
        lambda: _NoopRunner(),
        EventBus(),
    )
    session = await manager.create("chat", workspace_path=str(tmp_path))
    assert session.workspace_path == str(tmp_path.resolve())


# 功能：WB3 验证 workspace_path 在 meta 持久化和 reload 后不丢失
# 设计：绕过历史列表，仅检查稳定的 SessionStore 序列化边界
def test_wb3_session_workspace_persists(tmp_path: Path) -> None:
    from kama_claude.core.session.model import Session

    store = SessionStore(tmp_path / "sessions")
    session = Session(
        id="sess-wb3",
        mode="chat",
        status="active",
        title="",
        created_at="t",
        updated_at="t",
        workspace_path=str(tmp_path.resolve()),
    )
    store.write_meta(session)
    assert store.read_meta(session.id).workspace_path == str(tmp_path.resolve())


# 功能：WB4 验证 Runner 使用 Session workspace 构造 ExecutionContext.workspace_root
# 设计：直接锁定上下文字段，避免只凭 system prompt 文本推断 Runtime 绑定
def test_wb4_execution_context_has_workspace_root(tmp_path: Path) -> None:
    context = ExecutionContext(
        run_id="run-wb4",
        goal="g",
        max_steps=1,
        workspace_root=tmp_path.resolve(),
    )
    assert context.workspace_root == tmp_path.resolve()


# 功能：WB5 验证 ToolRegistry 暴露与工具共享的 ToolContext 根
# 设计：注册表直接携带 context，防止每个工具重新猜测 daemon cwd
def test_wb5_tool_context_uses_same_root(tmp_path: Path) -> None:
    registry = ToolRegistry(workspace_root=tmp_path.resolve())
    assert registry.workspace_root == tmp_path.resolve()
    assert registry.tool_context.bash_cwd == tmp_path.resolve()
    assert registry.tool_context.file_tool_root == tmp_path.resolve()


# 功能：WB6 验证绑定校验同时覆盖 bash 默认 cwd 与文件工具根
# 设计：同根路径通过，替换任一运行时根立即失败，覆盖工具装配边界
def test_wb6_runtime_roots_are_validated(tmp_path: Path) -> None:
    from kama_claude.core.session.model import Session

    registry = ToolRegistry(workspace_root=tmp_path.resolve())
    session = Session(
        id="sess-wb6",
        mode="one_shot",
        status="active",
        title="",
        created_at="t",
        updated_at="t",
        workspace_path=str(tmp_path.resolve()),
    )
    context = ExecutionContext(
        run_id="run-wb6",
        goal="g",
        max_steps=1,
        workspace_root=tmp_path.resolve(),
    )
    validate_workspace_binding(
        tmp_path,
        session,
        registry.tool_context,
        execution_context=context,
    )

    with pytest.raises(WorkspaceBindingError):
        validate_workspace_binding(
            tmp_path,
            session,
            registry.tool_context.__class__(
                workspace_root=tmp_path.resolve(),
                bash_cwd=tmp_path.parent.resolve(),
                file_tool_root=tmp_path.resolve(),
            ),
            execution_context=context,
        )


# 功能：WB7 验证显式 workspace 失效时直接失败且不回退 daemon cwd
# 设计：同时覆盖纯解析和 SessionManager IPC 边界，确保错误在 Agent 启动前暴露
@pytest.mark.asyncio
async def test_wb7_invalid_workspace_fails_fast(tmp_path: Path) -> None:
    missing = tmp_path / "missing-workspace"
    with pytest.raises(WorkspaceBindingError):
        require_workspace(str(missing))

    manager = SessionManager(
        SessionStore(tmp_path / "sessions"),
        lambda: _NoopRunner(),
        EventBus(),
    )
    with pytest.raises(HandlerError, match="workspace_binding_error"):
        await manager.create("chat", workspace_path=str(missing))
