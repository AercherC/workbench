"""AgentLoop 收尾提醒策略的 run 级组件。"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from kama_claude.core.context import ExecutionContext

if TYPE_CHECKING:
    from kama_claude.core.actions.tracker import ActionSemanticsTracker

__all__ = ["CompletionReminders"]

log = logging.getLogger("kama_claude.core.loop")

# 终止前验证提醒文本（A2，act/verify 闭环收尾）：end_turn 且 run 内仍有未验证的结构化改动时
# 注入一次并继续一步；声明“不是新需求”防止模型把提醒当目标变更而漂移（Recovery 设计 §5.3）
_END_VERIFY_REMINDER = (
    "<system-reminder>"
    "The workspace has structured changes (written or edited files) that were never "
    "verified in this run. This is not a new requirement and the original goal is "
    "unchanged: before finishing, run the relevant tests/lint via bash, or re-read "
    "the changed files to confirm the changes work."
    "</system-reminder>"
)

# 最新工作区变更后的本地验证成功时，给出一次基于结果的收尾判断提示。
_VERIFIED_CHANGES_CLOSEOUT = (
    "<system-reminder>"
    "The latest observed workspace changes were followed by a local verification command "
    "that exited successfully. If the original request is complete, provide the final "
    "response now. Continue only to resolve a specific unmet requirement."
    "</system-reminder>"
)

# 会话结束仪式（D2，Context Reset/Handoff 交接）：end_turn 且 run 内有工作区变更时
# 注入一次并继续一步，提示提交产物、更新计划与笔记——长任务由此给下一个会话留交接
_SESSION_END_RITUAL = (
    "<system-reminder>"
    "Session end ritual: the workspace has changes from this run. This is not a new "
    "requirement and the original goal is unchanged. Before finishing, close out the "
    "session: (1) if this workspace is a git repository, commit usable artifacts with "
    "a concise message (skip if there is no repository or nothing worth committing); "
    "(2) update the plan via task_update to reflect what is completed; (3) save a "
    "short handoff via note_save: what is done, what remains, and the next step."
    "</system-reminder>"
)


# 保存收尾策略配置与四个 run 级一次性状态，避免不同 AgentLoop 共享提醒进度
class CompletionReminders:
    """协调 A2 验证提醒、D2 会话仪式和验证后收尾提示。"""

    # 初始化两个策略开关与本 run 的四个独立状态，所有一次性状态从 False 开始
    def __init__(
        self,
        *,
        verify_before_end: bool,
        session_end_ritual: bool,
    ) -> None:
        self._verify_before_end = verify_before_end
        self._end_verify_reminded = False
        self._session_end_ritual = session_end_ritual
        self._end_ritual_fired = False
        self._verified_workspace_closeout_reminded = False
        self._workspace_changes_seen = False

    # 工具执行后记录变更事实，并在最新验证成功时追加一次收尾判断提示
    def after_tools(
        self,
        context: ExecutionContext,
        mutation_seen: bool,
        verified_after: bool,
    ) -> None:
        self._workspace_changes_seen |= mutation_seen
        if self._verified_workspace_closeout_reminded or not verified_after:
            return
        if not self._workspace_changes_seen:
            return
        self._verified_workspace_closeout_reminded = True
        context.append_step_note(_VERIFIED_CHANGES_CLOSEOUT)

    # 在 end_turn 前按 A2 优先、D2 接力规则注入提醒，返回是否延后当前终止
    def before_end_turn(
        self,
        context: ExecutionContext,
        tracker: ActionSemanticsTracker | None,
    ) -> bool:
        if (
            self._verify_before_end
            and not self._end_verify_reminded
            and context.step + 2 <= context.max_steps
            and tracker is not None
            and tracker.mutated_without_verify()
        ):
            self._end_verify_reminded = True
            log.info(
                "end_turn deferred: unverified mutations remain, "
                "run_id=%s step=%d",
                context.run_id,
                context.step,
            )
            context.append_step_note(_END_VERIFY_REMINDER)
            return True
        if (
            self._session_end_ritual
            and not self._end_ritual_fired
            and context.step + 2 <= context.max_steps
            and tracker is not None
            and tracker.has_workspace_mutations()
        ):
            self._end_ritual_fired = True
            log.info(
                "end_turn deferred: session end ritual, run_id=%s step=%d",
                context.run_id,
                context.step,
            )
            context.append_step_note(_SESSION_END_RITUAL)
            return True
        return False
