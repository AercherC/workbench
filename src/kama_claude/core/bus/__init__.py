"""
进程通信协议模型包。

职责：集中导出命令、响应、事件和信封模型，是客户端与 Core 的协议契约层。
架构位置：位于通信契约与传输层，连接独立客户端进程和 Core 内部命令、事件处理器。
主要流程：发送方构造协议模型并序列化，接收方校验后分派，事件再通过信封推送。
"""

from kama_claude.core.bus.commands import Command, PingCommand, PongResult
from kama_claude.core.bus.envelope import (
    INTERNAL_ERROR,
    INVALID_PARAMS,
    INVALID_REQUEST,
    METHOD_NOT_FOUND,
    PARSE_ERROR,
    JsonRpcError,
    JsonRpcErrorObject,
    JsonRpcRequest,
    JsonRpcSuccess,
    make_error,
)
from kama_claude.core.bus.events import (
    CoreStartedEvent,
    Event,
    LlmModelSelectedEvent,
    LlmTokenEvent,
    LlmUsageEvent,
    LogLineEvent,
    RunFinishedEvent,
    RunStartedEvent,
    StepFinishedEvent,
    StepStartedEvent,
    ToolCallFailedEvent,
    ToolCallFinishedEvent,
    ToolCallStartedEvent,
)

__all__ = [
    "Command",
    "CoreStartedEvent",
    "Event",
    "LogLineEvent",
    "LlmModelSelectedEvent",
    "LlmTokenEvent",
    "LlmUsageEvent",
    "RunFinishedEvent",
    "RunStartedEvent",
    "StepFinishedEvent",
    "StepStartedEvent",
    "ToolCallFailedEvent",
    "ToolCallFinishedEvent",
    "ToolCallStartedEvent",
    "INTERNAL_ERROR",
    "INVALID_PARAMS",
    "INVALID_REQUEST",
    "JsonRpcError",
    "JsonRpcErrorObject",
    "JsonRpcRequest",
    "JsonRpcSuccess",
    "METHOD_NOT_FOUND",
    "PARSE_ERROR",
    "PingCommand",
    "PongResult",
    "make_error",
]

