"""
IPC 信封协议。

职责：定义请求、成功、错误和事件推送的最外层 JSON 结构。
架构位置：位于通信契约与传输层，连接独立客户端进程和 Core 内部命令、事件处理器。
主要流程：原始 JSON 先解析为信封，服务器按类型路由，并统一包装结果或结构化错误。
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field


class JsonRpcRequest(BaseModel):
    """JSON-RPC 2.0 请求信封：客户端发来的命令载体。"""

    jsonrpc: Literal["2.0"] = "2.0"
    id: str
    method: str
    params: dict[str, Any] = Field(default_factory=dict)


class EventPushEnvelope(BaseModel):
    """服务器主动推送事件的外层信封，用于把 daemon 事件实时推送给订阅的客户端。"""

    kind: Literal["event"] = "event"
    event: dict[str, Any]  # Event.model_dump() 的序列化结果


class JsonRpcSuccess(BaseModel):
    """JSON-RPC 2.0 成功响应信封：携带命令执行结果。"""

    jsonrpc: Literal["2.0"] = "2.0"
    id: str
    result: Any


class JsonRpcErrorObject(BaseModel):
    """JSON-RPC 标准错误对象：包含错误码、简短消息与可选的附加数据。"""

    code: int
    message: str
    data: Any = None


class JsonRpcError(BaseModel):
    """JSON-RPC 2.0 错误响应信封：携带错误对象。"""

    jsonrpc: Literal["2.0"] = "2.0"
    id: str | None = None
    error: JsonRpcErrorObject


PARSE_ERROR = -32700      # 解析错误
INVALID_REQUEST = -32600  # 请求格式错误
METHOD_NOT_FOUND = -32601 # 方法不存在
INVALID_PARAMS = -32602   # 参数错误
INTERNAL_ERROR = -32603   # 服务器内部错误


class HandlerError(Exception):
    """命令 handler 抛出此异常，SocketServer 将其转换为结构化 JSON-RPC 错误响应。"""

    def __init__(self, code: int, message: str, data: Any = None) -> None:
        super().__init__(message)
        self.code = code
        self.data = data


# 构造一个 JSON-RPC 错误响应对象
def make_error(id: str | None, code: int, message: str, data: Any = None) -> JsonRpcError:
    return JsonRpcError(id=id, error=JsonRpcErrorObject(code=code, message=message, data=data))

