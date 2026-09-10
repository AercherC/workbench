"""
KamaClaude —— 本地 Claude Code Agent 运行时。

职责：暴露包版本号，作为协议握手与日志中的运行时身份标识。
架构位置：位于整个运行时的最外层，被 Core、CLI、TUI 与 Eval 共同依赖。
主要流程：Core 启动与 ping 响应时读取 __version__，客户端据此确认与服务端一致。
"""

__version__ = "0.0.1"
