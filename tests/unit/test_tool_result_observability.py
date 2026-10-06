"""工具结构化执行结果的 Runtime 观测回归测试。"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest
from pydantic import BaseModel

from kama_claude.core.bus.events import ToolCallFailedEvent, ToolCallFinishedEvent
from kama_claude.core.events.bus import EventBus
from kama_claude.core.llm.types import ToolCallBlock
from kama_claude.core.tools import invocation
from kama_claude.core.tools.base import BaseTool, ToolResult
from kama_claude.core.tools.builtin.read_file import ReadFileTool
from kama_claude.core.tools.file_state import FileStateRegistry
from kama_claude.core.tools.registry import ToolRegistry


# 构造跨平台 Python 子进程命令，避免依赖 bash/cmd 的退出语法差异。
def _python_exit_command(code: int) -> str:
    executable = Path(sys.executable).as_posix()
    return f'"{executable}" -c "import sys; sys.exit({code})"'


# 执行一次真实 invocation 路径并收集其结构化工具事件。
async def _invoke_tool(
    tool: BaseTool,
    params: dict[str, object],
) -> tuple[ToolResult, list[BaseModel]]:
    events: list[BaseModel] = []

    # 收集总线事件，保持测试只观察公开 Runtime 事件而不调用内部发布逻辑。
    async def collect(event: BaseModel) -> None:
        events.append(event)

    bus = EventBus()
    bus.subscribe(collect)
    registry = ToolRegistry()
    registry.register(tool)
    result = await invocation.invoke_tool(
        registry,
        ToolCallBlock(id="observability-call", name=tool.name, input=params),
        bus,
        "observability-run",
    )
    return result, events


class _RaisingTool(BaseTool):
    """用于区分工具异常与进程非零退出的最小工具。"""

    name = "raising_tool"
    description = "raise an internal tool exception"
    input_schema: dict[str, object] = {"type": "object"}

    # 直接抛出实现异常，验证 invocation 的既有 failed 语义。
    async def invoke(self, params: dict[str, object]) -> ToolResult:
        raise RuntimeError("synthetic tool exception")


class _WorkspaceChangeTool(BaseTool):
    """为事件链路测试返回可配置的已观测文件变化。"""

    name = "workspace_change"
    description = "返回测试用的工作区变化事实"
    input_schema: dict[str, object] = {"type": "object"}

    # 初始化合成工具失败状态，控制 finished/failed 两条事件链。
    def __init__(self, *, failed: bool) -> None:
        self._failed = failed

    # 返回一个合成工具结果，验证 invocation 不丢失成功或失败前的变化事实。
    async def invoke(self, params: dict[str, object]) -> ToolResult:
        return ToolResult(
            content="partial result",
            is_error=self._failed,
            error_type="runtime_error" if self._failed else None,
            workspace_changes=["copied.py"],
        )


# 功能：验证 Bash exit 0 的真实退出码沿 ToolResult 和 finished event 传播
# 设计：通过真实 invocation 路径观察事件，确保成功 taxonomy 与 exit_code 同时成立
@pytest.mark.asyncio
async def test_l01_bash_exit_zero_is_structured() -> None:
    from kama_claude.core.tools.builtin.bash import BashTool

    result, events = await _invoke_tool(
        BashTool(),
        {"command": _python_exit_command(0), "timeout": 30},
    )
    finished = [event for event in events if isinstance(event, ToolCallFinishedEvent)]
    failed = [event for event in events if isinstance(event, ToolCallFailedEvent)]
    assert not result.is_error
    assert result.exit_code == 0
    assert len(finished) == 1
    assert finished[0].exit_code == 0
    assert not failed


# 功能：验证 Bash 非零退出码进入 failed event 但不改变既有失败 taxonomy
# 设计：同时断言 ToolResult 与事件保留同一个真实整数，禁止依赖文本中的 [exit N]
@pytest.mark.asyncio
async def test_l02_bash_nonzero_exit_is_structured_failure() -> None:
    from kama_claude.core.tools.builtin.bash import BashTool

    result, events = await _invoke_tool(
        BashTool(),
        {"command": _python_exit_command(7), "timeout": 30},
    )
    finished = [event for event in events if isinstance(event, ToolCallFinishedEvent)]
    failed = [event for event in events if isinstance(event, ToolCallFailedEvent)]
    assert result.is_error
    assert result.exit_code == 7
    assert not finished
    assert len(failed) == 1
    assert failed[0].exit_code == 7


# 功能：验证非进程 read_file 工具不会伪造进程退出码
# 设计：成功事件仍保持 finished taxonomy，但 exit_code 必须为 None
@pytest.mark.asyncio
async def test_l03_non_process_tool_has_no_exit_code(tmp_path: Path) -> None:
    path = tmp_path / "sample.txt"
    path.write_text("observed", encoding="utf-8")
    result, events = await _invoke_tool(
        ReadFileTool(tmp_path, FileStateRegistry()),
        {"path": path.name},
    )
    finished = [event for event in events if isinstance(event, ToolCallFinishedEvent)]
    assert not result.is_error
    assert result.exit_code is None
    assert len(finished) == 1
    assert finished[0].exit_code is None


# 功能：验证工具内部异常保持 failed 语义且不冒充进程退出
# 设计：异常没有真实 process return code，ToolResult 与 failed event 都必须为 None
@pytest.mark.asyncio
async def test_l04_tool_exception_has_no_exit_code() -> None:
    result, events = await _invoke_tool(_RaisingTool(), {})
    finished = [event for event in events if isinstance(event, ToolCallFinishedEvent)]
    failed = [event for event in events if isinstance(event, ToolCallFailedEvent)]
    assert result.is_error
    assert result.exit_code is None
    assert not finished
    assert len(failed) == 1
    assert failed[0].exit_code is None


# 功能：验证已观测 workspace 路径沿 invocation 进入成功和失败事件
# 设计：失败也可能发生在文件副作用之后，事件必须保留同一份路径证据
@pytest.mark.parametrize("failed", [False, True])
@pytest.mark.asyncio
async def test_workspace_changes_are_preserved_in_terminal_events(failed: bool) -> None:
    result, events = await _invoke_tool(_WorkspaceChangeTool(failed=failed), {})
    terminal = [
        event
        for event in events
        if isinstance(event, (ToolCallFinishedEvent, ToolCallFailedEvent))
    ]
    assert len(terminal) == 1
    assert result.workspace_changes == ["copied.py"]
    assert terminal[0].workspace_changes == ["copied.py"]
    assert isinstance(terminal[0], ToolCallFailedEvent) is failed
