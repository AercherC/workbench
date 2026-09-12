"""
动作语义模型（正交属性定义）。

职责：定义 ActionKind / WorkspaceEffect 两个正交枚举与 ActionSemantics 画像数据类。
独立成模块是为了让 shell.py 只依赖模型、不依赖 profile_action，
避免 semantics ⇄ shell 循环导入。

公开类型由 semantics.py 再导出（公共 API 不变）。
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum


class ActionKind(StrEnum):
    """这个动作"是什么类型的事"。与呈现无关，纯语义；与 WorkspaceEffect 正交。"""

    READ = "read"        # 读工作区：read_file / list_dir / glob / grep
    WRITE = "write"      # 结构化写工具：write_file / edit（bash 永远不是 WRITE）
    SHELL = "shell"      # bash / 任意 shell 命令（副作用统一按黑盒 POSSIBLE 处理）
    PLAN = "plan"        # 规划与编排：task_plan / task_update / task_list / task_get / spawn_agent
    COMM = "comm"        # 预留：对外通信类工具（当前无实例）
    OTHER = "other"      # 未登记工具（保守兜底）


class WorkspaceEffect(StrEnum):
    """这个动作"会不会改动工作区"。与 ActionKind 正交。

    口径拍板（Phase 3 §Q2）：只有结构化写工具判 DEFINITE；bash 是黑盒，
    一律 POSSIBLE，不做文本级写盘猜测（结构化口径与 Observer/evals 一致）。
    """

    NONE = "none"          # 确定无副作用（纯读）
    POSSIBLE = "possible"  # 可能有副作用且无法排除（一切未知/黑盒命令的默认值）
    DEFINITE = "definite"  # 确定有副作用（结构化写工具）


@dataclass(frozen=True)
class ActionSemantics:
    """一次工具调用的语义画像：三个正交属性，缺一不可。"""

    kind: ActionKind
    workspace_effect: WorkspaceEffect
    is_verification: bool


__all__ = ["ActionKind", "ActionSemantics", "WorkspaceEffect"]
