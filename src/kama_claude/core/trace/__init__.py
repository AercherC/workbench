"""
追踪包。

职责：集中导出追踪记录模型与异步写入器，统一系统可观测性的对外入口。
架构位置：位于可观测性基础设施层，接收核心运行事实并提供持久化、广播或复盘能力。
主要流程：埋点构造 TraceRecord，TraceWriter 异步落盘为 JSONL，CLI trace 再按条件读取。
"""

from kama_claude.core.trace.record import TraceRecord
from kama_claude.core.trace.writer import TraceWriter

__all__ = ["TraceRecord", "TraceWriter"]
