"""
内置工具包。

职责：集中导出 Agent 默认可见的本地工具，是能力层的默认装配点。
架构位置：位于 Agent 能力执行层，由 AgentLoop 调用，并受工具注册、权限和外部协议约束。
主要流程：Runner 从本包导入工具类并注册进 ToolRegistry，模型再按 schema 选择调用。
"""

from kama_claude.core.tools.builtin.bash import BashTool
from kama_claude.core.tools.builtin.edit import EditTool
from kama_claude.core.tools.builtin.glob import GlobTool
from kama_claude.core.tools.builtin.grep import GrepTool
from kama_claude.core.tools.builtin.list_dir import ListDirTool
from kama_claude.core.tools.builtin.note_save import NoteSaveTool
from kama_claude.core.tools.builtin.read_file import ReadFileTool
from kama_claude.core.tools.builtin.task_get import TaskGetTool
from kama_claude.core.tools.builtin.task_list import TaskListTool
from kama_claude.core.tools.builtin.task_plan import TaskPlanTool
from kama_claude.core.tools.builtin.task_update import TaskUpdateTool
from kama_claude.core.tools.builtin.write_file import WriteFileTool

__all__ = [
    "BashTool",
    "EditTool",
    "GlobTool",
    "GrepTool",
    "ListDirTool",
    "NoteSaveTool",
    "ReadFileTool",
    "TaskGetTool",
    "TaskListTool",
    "TaskPlanTool",
    "TaskUpdateTool",
    "WriteFileTool",
]
