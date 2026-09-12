"""
上下文文件加载器。

职责：安全读取全局与项目 context.md，为 Agent 注入人工维护的长期说明。
架构位置：位于上下文管理层，为 AgentRunner 和 AgentLoop 提供长期信息及窗口控制。
主要流程：检查文件存在性和可读性，返回文本；缺失时提供空上下文而不中断运行。
"""

from __future__ import annotations

from pathlib import Path


# 读取指定路径的 context.md，路径不存在或内容为空时返回空字符串
def load_context_file(path: Path) -> str:
    p = path.expanduser()
    if not p.exists():
        return ""
    # errors=replace：context 注入是辅助信息，文件编码错误不应中断 run
    return p.read_text(encoding="utf-8", errors="replace").strip()

