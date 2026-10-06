"""保存真实工具结果中的有限终态事实，并在收尾阶段注入上下文。"""

from __future__ import annotations

from kama_claude.core.actions.semantics import WorkspaceEffect, profile_action
from kama_claude.core.context import ExecutionContext
from kama_claude.core.llm.types import ToolCallBlock
from kama_claude.core.tools.base import ToolResult
from kama_claude.core.tools.errors import is_control_outcome

_MAX_FACTS_PER_KIND = 16


class FinalizationFacts:
    """跟踪单次 Agent run 的工具事实，防止收尾提示脱离实际执行结果。"""

    # 初始化四类有限事实以及提示注入版本。
    def __init__(self) -> None:
        self._facts: dict[str, list[str]] = {
            "successful_mutations": [],
            "failed_actions": [],
            "denied_actions": [],
            "verification": [],
        }
        self._revision = 0
        self._injected_revision = -1
        # 独立记录最新真实变更是否待验证，不受历史提示事实清单容量影响。
        self._pending_verification = False

    # 生成不含完整参数的事实目标，避免最终提示泄露大段内容或敏感载荷。
    @staticmethod
    def _fact_target(tc: ToolCallBlock) -> str:
        raw = tc.input.get("path") or tc.input.get("command") or ""
        target = " ".join(str(raw).split())
        if len(target) > 120:
            target = target[:117] + "..."
        return f"{tc.name}{(': ' + target) if target else ''}"

    # 在本 run 的有限事实清单中追加去重条目并递增注入版本。
    def _append_fact(self, kind: str, value: str) -> None:
        facts = self._facts[kind]
        if value in facts or len(facts) >= _MAX_FACTS_PER_KIND:
            return
        facts.append(value)
        self._revision += 1

    # 根据真实工具结果记录成功写入、失败、控制拒绝和验证事实。
    def record(self, tc: ToolCallBlock, result: ToolResult) -> None:
        profile = profile_action(tc.name, dict(tc.input))
        target = self._fact_target(tc)
        changed_count = len(result.workspace_changes or [])
        if changed_count:
            target += f" (observed {changed_count} changed workspace file(s))"
            # 观测到变更优先于本次工具的画像，验证工具不能凭同一结果自证完成。
            self._pending_verification = True
        if result.is_error:
            if is_control_outcome(result.error_type):
                self._append_fact(
                    "denied_actions", f"{target}: {result.error_type or 'control_denied'}"
                )
            else:
                self._append_fact(
                    "failed_actions", f"{target}: {result.error_type or 'runtime_error'}"
                )
            return

        if profile.workspace_effect is WorkspaceEffect.DEFINITE:
            self._pending_verification = True
        if profile.workspace_effect is WorkspaceEffect.DEFINITE or changed_count:
            self._append_fact("successful_mutations", target)
        elif profile.is_verification:
            self._pending_verification = False
            self._append_fact("verification", target)

    # 在预算接近耗尽时注入本 run 事实，使最终回答与真实结果一致。
    def inject(self, context: ExecutionContext) -> None:
        remaining = max(0, context.max_steps - context.step)
        if remaining > 3 or self._revision == self._injected_revision:
            return
        labels = (
            ("Successful mutations", "successful_mutations"),
            ("Denied/failed actions", "denied_actions"),
            ("Execution failures", "failed_actions"),
            ("Verification", "verification"),
        )
        lines = ["Runtime facts you must reconcile before answering:"]
        has_facts = False
        for title, key in labels:
            values = self._facts[key]
            if not values:
                continue
            has_facts = True
            lines.append(f"{title}:")
            lines.extend(f"- {value}" for value in values)
        if not has_facts:
            return
        lines.append("Do not claim denied or failed actions occurred successfully.")
        context.append_step_note("\n".join(lines))
        self._injected_revision = self._revision

    # 返回最新真实变更是否仍待验证，避免由历史提示事实反推当前状态。
    def has_unverified_mutation(self) -> bool:
        return self._pending_verification
