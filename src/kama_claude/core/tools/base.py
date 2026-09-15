"""
工具抽象与结果模型。

职责：规定所有内置、MCP 和子 Agent 工具必须遵循的名称、参数和调用接口。
架构位置：位于 Agent 能力执行层，由 AgentLoop 调用，并受工具注册、权限和外部协议约束。
主要流程：注册表读取工具定义交给模型，调用器执行 invoke，并以 ToolResult 统一成功和错误。
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import ClassVar

from pydantic import BaseModel


@dataclass
class ToolResult:
    """统一表示工具调用成功内容或结构化错误。"""

    content: str
    is_error: bool = False
    # "runtime_error" | "timeout" | "schema_error" | "permission_denied" | "rate_limited"
    error_type: str | None = None


@dataclass(frozen=True)
class ToolPreflightResult:
    """表示工具执行前的无副作用校验结果。"""

    ok: bool = True
    content: str = ""
    error_type: str = "precondition"


class BaseTool(ABC):
    """规定所有 Agent 工具必须实现的定义和异步调用接口。"""

    name: str
    description: str
    input_schema: dict[str, object]
    params_model: ClassVar[type[BaseModel] | None] = None

    # 在权限审批前执行无副作用的确定性前置检查
    def preflight(self, params: dict[str, object]) -> ToolPreflightResult:
        return ToolPreflightResult()

    # 执行工具调用，返回结果或错误
    @abstractmethod
    async def invoke(self, params: dict[str, object]) -> ToolResult: ...

