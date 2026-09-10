"""
会话管理包。

职责：集中导出会话内存管理器与磁盘存储，是 Core 持有对话状态的对外入口。
架构位置：位于 Core 核心运行层，连接 IPC 服务、Agent 执行循环及各领域组件。
主要流程：SessionManager 串行化同一会话的消息，SessionStore 负责 thread/meta/notes 落盘。
"""

from kama_claude.core.session.manager import SessionManager
from kama_claude.core.session.store import SessionStore

__all__ = ["SessionManager", "SessionStore"]
