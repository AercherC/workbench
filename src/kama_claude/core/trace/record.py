"""
追踪记录模型。

职责：定义可跨 IPC、事件和 LLM 三层统一落盘的一条 trace 记录结构。
架构位置：位于可观测性基础设施层，接收核心运行事实并提供持久化、广播或复盘能力。
主要流程：各埋点构造 TraceRecord，TraceWriter 序列化为 JSONL 追加落盘，CLI 再按层与方向过滤读取。
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict

# 追踪记录所属的三层之一：IPC 协议、进程内事件、LLM 调用
TraceLayer = Literal["ipc", "event", "llm"]


class TraceRecord(BaseModel):
    """封装一条统一格式的系统追踪记录。"""

    model_config = ConfigDict(extra="ignore")

    ts: str
    direction: str
    layer: TraceLayer
    kind: str
    run_id: str | None = None
    step: int | None = None
    client_id: str | None = None
    data: dict[str, Any]
