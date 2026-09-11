"""
动作语义层（Action Semantics Layer，Phase 3）。

职责：为每次工具调用产出一份**正交语义画像** ActionSemantics，作为全系统唯一的
动作语义权威入口（profile_action），供 ActivityKind 派生、Observer 判定、
ActionSemanticsTracker 记录与 Eval 对账共同引用，消灭重复分类表。

架构位置：位于可观测性基础设施层的状态/画像子层。**不依赖 core/events**（导入方向
铁律：core/events/* → core/actions/* 单向），不参与 Agent 执行决策。

设计边界（本层刻意不做的事）：
1. 不干预：只产出画像，不写回 context、不注入提示、不改变 loop/tool/permission 行为；
2. RetrySafety **只存储、不消费**：Phase 3 运行时没有任何代码路径读取它做决策
   （不拦截重试、不改变重试次数），仅随画像/快照记录，供 Recovery 阶段作决策输入；
3. bash 剖析是启发式：未知命令默认 POSSIBLE，仅高置信写盘证据才 DEFINITE（见 shell.py）。

枚举与数据类定义在 model.py（避免与 shell.py 循环导入），此处再导出保持公共 API。
"""

from __future__ import annotations

from collections.abc import Mapping

from kama_claude.core.actions.model import (
    ActionKind,
    ActionSemantics,
    RetrySafety,
    WorkspaceEffect,
)
from kama_claude.core.actions.shell import (
    is_verification_command,
    profile_shell_effect,
    retry_safety_for_effect,
)

__all__ = [
    "ActionKind",
    "ActionSemantics",
    "RetrySafety",
    "WorkspaceEffect",
    "profile_action",
]

# 只读/检索类工具（原 activity._READ_TOOLS，随语义表统一迁入；activity 改为派生引用）
_READ_TOOLS = frozenset({"read_file", "list_dir", "glob", "grep"})
# 规划与任务编排类工具（原 activity._PLAN_TOOLS）
_PLAN_TOOLS = frozenset({"task_plan", "task_update", "task_list", "task_get", "spawn_agent"})


# 动作语义唯一权威入口：按工具名与参数产出正交语义画像
def profile_action(tool_name: str, params: Mapping[str, object]) -> ActionSemantics:
    """把一次工具调用剖析为 ActionSemantics。

    消费方（ActivityKind / Observer / Tracker / Eval）一律从本函数的结果**派生**
    各自的判定视图，不得另立分类表。
    """
    if tool_name == "bash":
        command = params.get("command")
        command_str = command if isinstance(command, str) else None
        effect = profile_shell_effect(command_str)
        return ActionSemantics(
            kind=ActionKind.SHELL,
            workspace_effect=effect,
            is_verification=is_verification_command(command_str),
            retry_safety=retry_safety_for_effect(effect),
        )
    if tool_name in _READ_TOOLS:
        return ActionSemantics(
            kind=ActionKind.READ,
            workspace_effect=WorkspaceEffect.NONE,
            is_verification=False,
            retry_safety=RetrySafety.SAFE,
        )
    if tool_name in _PLAN_TOOLS:
        return ActionSemantics(
            kind=ActionKind.PLAN,
            workspace_effect=WorkspaceEffect.NONE,
            is_verification=False,
            retry_safety=RetrySafety.SAFE,
        )
    if tool_name == "write_file":
        # 结构化写：DEFINITE；失败可能部分生效（截断后未写完），重试安全保守记 UNKNOWN
        return ActionSemantics(
            kind=ActionKind.WRITE,
            workspace_effect=WorkspaceEffect.DEFINITE,
            is_verification=False,
            retry_safety=RetrySafety.UNKNOWN,
        )
    # 未登记工具：保守兜底（可能有副作用、重试安全性未知）
    return ActionSemantics(
        kind=ActionKind.OTHER,
        workspace_effect=WorkspaceEffect.POSSIBLE,
        is_verification=False,
        retry_safety=RetrySafety.UNKNOWN,
    )
