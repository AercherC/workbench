"""
工具注册表。

职责：保存本次 Agent run 可见工具，并提供名称查找和模型 schema 列表。
架构位置：位于 Agent 能力执行层，由 AgentLoop 调用，并受工具注册、权限和外部协议约束。
主要流程：Runner 注册允许的工具，AgentLoop 将定义发给模型，调用器再按名称取出实例。
"""

from __future__ import annotations

from pathlib import Path

from kama_claude.core.tools.base import BaseTool
from kama_claude.core.tools.workspace import ToolContext


class ToolRegistry:
    """保存本次运行可用的工具实例并提供名称检索。"""

    # 初始化本次 run 的工具注册表，并固定所有工具共享的 workspace 根
    def __init__(self, workspace_root: Path | None = None) -> None:
        self._tools: dict[str, BaseTool] = {}
        self._tool_context = ToolContext(
            workspace_root=workspace_root,
            bash_cwd=workspace_root,
            file_tool_root=workspace_root,
        )

    # 返回本次 run 的不可变工具 workspace 上下文
    @property
    def tool_context(self) -> ToolContext:
        return self._tool_context

    # 返回工具注册表固定的 workspace 根
    @property
    def workspace_root(self) -> Path | None:
        return self._tool_context.workspace_root

    # 注册工具；同名覆盖
    def register(self, tool: BaseTool) -> None:
        self._tools[tool.name] = tool

    # 按名称查找工具，不存在返回 None
    def get(self, name: str) -> BaseTool | None:
        return self._tools.get(name)

    # 返回所有工具的 Anthropic 格式 schema 列表
    def tool_schemas(self) -> list[dict[str, object]]:
        return [
            {
                "name": tool.name,
                "description": tool.description,
                "input_schema": tool.input_schema,
            }
            for tool in self._tools.values()
        ]
