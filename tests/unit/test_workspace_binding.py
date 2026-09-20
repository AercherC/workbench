"""
会话 workspace 绑定的单元测试。

覆盖三层：
1. workspace.resolve_workspace / resolve_tool_path 的纯函数语义（含 Windows 根形式边界）；
2. 内置文件系统工具在 workspace 绑定 / 未绑定（None）两种形态下的行为不变量；
3. runner._build_registry 把 workspace 透传给文件系统工具与 SpawnAgentTool。
"""

from __future__ import annotations

from pathlib import Path

import pytest

from kama_claude.core.config import KamaConfig
from kama_claude.core.runner import AgentRunner
from kama_claude.core.subagent.tool import SpawnAgentTool
from kama_claude.core.task.plan_manager import PlanManager
from kama_claude.core.tools.builtin.bash import BashTool
from kama_claude.core.tools.builtin.list_dir import ListDirTool
from kama_claude.core.tools.builtin.read_file import ReadFileTool
from kama_claude.core.tools.builtin.write_file import WriteFileTool
from kama_claude.core.tools.workspace import (
    WorkspaceBindingError,
    require_workspace,
    resolve_tool_path,
    resolve_workspace,
    validate_workspace_binding,
)

# ---------- 1. 纯函数语义 ----------


def test_resolve_workspace_none_stays_none() -> None:
    assert resolve_workspace(None) is None


def test_resolve_workspace_rejects_nonexistent_dir(tmp_path: Path) -> None:
    assert resolve_workspace(tmp_path / "no-such-dir") is None
    # 文件路径也不是目录
    f = tmp_path / "file.txt"
    f.write_text("x", encoding="utf-8")
    assert resolve_workspace(f) is None


def test_resolve_workspace_accepts_existing_dir(tmp_path: Path) -> None:
    assert resolve_workspace(str(tmp_path)) == tmp_path


def test_resolve_tool_path_relative_joins_workspace(tmp_path: Path) -> None:
    assert resolve_tool_path("a/b.txt", tmp_path) == tmp_path / "a" / "b.txt"


def test_resolve_tool_path_none_keeps_relative_semantics() -> None:
    # workspace 为 None：相对路径原样返回（等价于按 daemon cwd 解析）
    assert resolve_tool_path("a/b.txt", None) == Path("a/b.txt")


def test_resolve_tool_path_absolute_bypasses_workspace(tmp_path: Path) -> None:
    absolute = tmp_path / "elsewhere.txt"
    assert resolve_tool_path(str(absolute), tmp_path / "ws") == absolute


@pytest.mark.skipif(not hasattr(Path(), "drive"), reason="Windows-only rooted path semantics")
def test_resolve_tool_path_windows_rooted_form_is_not_joined(tmp_path: Path) -> None:
    # Windows 的 "/tmp" 不是 is_absolute（无盘符）但有 root，不应被拼进 workspace
    assert resolve_tool_path("/tmp/x", tmp_path) == Path("/tmp/x")


def test_resolve_tool_path_dot_resolves_to_workspace(tmp_path: Path) -> None:
    # ListDir 默认 path="."：应解析为 workspace 本身
    assert resolve_tool_path(".", tmp_path) == tmp_path


# ---------- 2. 内置工具行为 ----------


async def test_read_and_write_file_use_workspace_relative_paths(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "notes.txt").write_text("hello", encoding="utf-8")

    reader = ReadFileTool(ws)
    result = await reader.invoke({"path": "notes.txt"})
    assert result.is_error is False
    assert "hello" in result.content

    writer = WriteFileTool(ws)
    result = await writer.invoke({"path": "out/deep.txt", "content": "ok"})
    assert result.is_error is False
    # 相对路径落在 workspace 内，而不是进程 cwd
    assert (ws / "out" / "deep.txt").read_text(encoding="utf-8") == "ok"


async def test_list_dir_defaults_to_workspace(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "marker.txt").write_text("", encoding="utf-8")

    tool = ListDirTool(ws)
    result = await tool.invoke({})  # 默认 path="."
    assert result.is_error is False
    assert "marker.txt" in result.content


async def test_bash_runs_in_workspace(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "marker.txt").write_text("cwd-marker", encoding="utf-8")

    tool = BashTool(ws)
    # 断言与 shell 无关：bash 用 cat，cmd 回退用 type（裸 cd 在 bash 下无输出）
    cmd = "cat marker.txt" if tool._bash is not None else "type marker.txt"
    result = await tool.invoke({"command": cmd, "timeout": 30})
    assert result.is_error is False
    # 相对路径按 workspace 解析，命令确实在该目录下执行
    assert "cwd-marker" in result.content


async def test_unbound_tools_keep_daemon_cwd_semantics(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # 设计不变量：workspace 为 None 时与旧行为逐字节一致 —— 相对路径按进程 cwd 解析
    cwd_dir = tmp_path / "cwd"
    cwd_dir.mkdir()
    (cwd_dir / "legacy.txt").write_text("old", encoding="utf-8")
    monkeypatch.chdir(cwd_dir)

    reader = ReadFileTool()  # 不传 workspace
    result = await reader.invoke({"path": "legacy.txt"})
    assert result.is_error is False
    assert "old" in result.content

    writer = WriteFileTool()
    result = await writer.invoke({"path": "made.txt", "content": "n"})
    assert result.is_error is False
    assert (cwd_dir / "made.txt").exists()

    lister = ListDirTool()
    result = await lister.invoke({})
    assert result.is_error is False
    assert "legacy.txt" in result.content


async def test_absolute_path_escapes_workspace_bound_tools(tmp_path: Path) -> None:
    # 绑定了 workspace 也不该拦绝对路径：绝对路径原样保留（权限层另行把关）
    ws = tmp_path / "ws"
    ws.mkdir()
    outside = tmp_path / "outside.txt"
    outside.write_text("far", encoding="utf-8")

    result = await ReadFileTool(ws).invoke({"path": str(outside)})
    assert result.is_error is False
    assert "far" in result.content


# ---------- 3. runner / subagent 注入 ----------


def _runner() -> AgentRunner:
    return AgentRunner(KamaConfig())


def test_build_registry_injects_workspace(tmp_path: Path) -> None:
    registry = _runner()._build_registry(
        PlanManager(tmp_path / "tasks"), workspace=tmp_path / "ws"
    )
    for name in ("read_file", "bash", "write_file", "list_dir"):
        tool = registry.get(name)
        assert tool is not None
        assert getattr(tool, "_workspace") == tmp_path / "ws", name


def test_build_registry_without_workspace_keeps_none(tmp_path: Path) -> None:
    registry = _runner()._build_registry(PlanManager(tmp_path / "tasks"))
    for name in ("read_file", "bash", "write_file", "list_dir"):
        tool = registry.get(name)
        assert tool is not None
        assert getattr(tool, "_workspace") is None, name


def test_spawn_agent_tool_receives_workspace(tmp_path: Path) -> None:
    from kama_claude.core.events.bus import EventBus
    from kama_claude.core.subagent.registry import BackgroundTaskRegistry

    ws = tmp_path / "ws"
    tool = SpawnAgentTool(
        provider=None,  # type: ignore[arg-type]
        parent_bus=EventBus(),
        parent_run_id="run-test",
        permission_manager=None,
        max_steps=8,
        task_registry=BackgroundTaskRegistry(),
        runs_dir=tmp_path,
        session_id="",
        workspace=ws,
    )
    assert tool._workspace == ws


# 功能：验证显式 workspace 被规范化为绝对 canonical 目录
# 设计：使用真实临时目录覆盖成功路径，并断言失效路径抛出专用错误而不是返回 None
def test_require_workspace_is_strict_for_explicit_paths(tmp_path: Path) -> None:
    assert require_workspace(str(tmp_path)) == tmp_path.resolve()
    with pytest.raises(WorkspaceBindingError):
        require_workspace(str(tmp_path / "missing"))


# 功能：验证工具上下文、ExecutionContext 与 Session 的 workspace 身份完全一致
# 设计：先用同一根目录验证 WB1-WB6，再替换一个字段触发 WB7 fail-fast
def test_validate_workspace_binding_checks_all_runtime_roots(tmp_path: Path) -> None:
    from kama_claude.core.context import ExecutionContext
    from kama_claude.core.session.model import Session
    from kama_claude.core.tools.workspace import ToolContext

    session = Session(
        id="sess-wb",
        mode="one_shot",
        status="active",
        title="",
        created_at="t",
        updated_at="t",
        workspace_path=str(tmp_path.resolve()),
    )
    context = ExecutionContext(
        run_id="run-wb",
        goal="g",
        max_steps=1,
        workspace_root=tmp_path.resolve(),
    )
    tools = ToolContext(
        workspace_root=tmp_path.resolve(),
        bash_cwd=tmp_path.resolve(),
        file_tool_root=tmp_path.resolve(),
    )
    validate_workspace_binding(tmp_path, session, tools, execution_context=context)

    with pytest.raises(WorkspaceBindingError):
        validate_workspace_binding(
            tmp_path,
            session,
            ToolContext(
                workspace_root=tmp_path.resolve(),
                bash_cwd=tmp_path.parent.resolve(),
                file_tool_root=tmp_path.resolve(),
            ),
            execution_context=context,
        )
