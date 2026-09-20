"""
Agent 推理执行循环。

职责：系统核心状态机，协调模型响应、工具执行、权限和上下文压缩。
架构位置：位于 Core 核心运行层，连接 IPC 服务、Agent 执行循环及各领域组件。
主要流程：向模型提交上下文，消费流式响应，按相邻分组执行工具（只读段并行、
写后未验证时注入提醒）并回填结果，直至完成、失败或达到步骤上限。
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

from kama_claude.core.actions.semantics import (
    ActionKind,
    ActionSemantics,
    WorkspaceEffect,
    profile_action,
)
from kama_claude.core.bus.events import StepFinishedEvent, StepStartedEvent
from kama_claude.core.compact.budget import truncate_tool_output
from kama_claude.core.context import ExecutionContext
from kama_claude.core.events.bus import EventBus
from kama_claude.core.llm.base import LLMProvider
from kama_claude.core.llm.types import ToolCallBlock
from kama_claude.core.run_state import ExecutionPhase, write_run_checkpoint
from kama_claude.core.test_faults import crash_if
from kama_claude.core.tools.base import ToolResult
from kama_claude.core.tools.errors import is_control_outcome
from kama_claude.core.tools.invocation import invoke_tool
from kama_claude.core.tools.registry import ToolRegistry
from kama_claude.core.tools.workspace import WorkspaceBindingError

if TYPE_CHECKING:
    from kama_claude.core.actions.tracker import ActionSemanticsTracker
    from kama_claude.core.compact.compactor import Compactor
    from kama_claude.core.loop_guard import RepetitionGuard
    from kama_claude.core.permissions.manager import PermissionManager
    from kama_claude.core.subagent.registry import BackgroundTaskRegistry


log = logging.getLogger(__name__)

def _now() -> str:
    return datetime.now(UTC).isoformat()


# 写后验证提醒文本（act/verify 闭环）：注入在 tool_result 消息尾部，每个含未验证写成功的步骤最多一次
_VERIFY_REMINDER = (
    "<system-reminder>"
    "Files were modified with write_file in this step but not verified yet. "
    "Before relying on these changes or finishing the task, verify them: "
    "run the relevant tests/lint via bash, or re-read the changed files."
    "</system-reminder>"
)

# 终止前验证提醒文本（A2，act/verify 闭环收尾）：end_turn 且 run 内仍有未验证的结构化改动时
# 注入一次并继续一步；声明"不是新需求"防止模型把提醒当目标变更而漂移（Recovery 设计 §5.3）
_END_VERIFY_REMINDER = (
    "<system-reminder>"
    "The workspace has structured changes (written or edited files) that were never "
    "verified in this run. This is not a new requirement and the original goal is "
    "unchanged: before finishing, run the relevant tests/lint via bash, or re-read "
    "the changed files to confirm the changes work."
    "</system-reminder>"
)

# 会话结束仪式（D2，Context Reset/Handoff 交接）：end_turn 且 run 内有结构化改动时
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

_MAX_FACTS_PER_KIND = 16


# 判定能否并入相邻并行段：只有语义层画像为 READ+NONE 的纯读调用满足；
# bash 黑盒（POSSIBLE）、结构化写（DEFINITE）、规划/未知工具一律保持串行
def _parallel_safe(profile: ActionSemantics) -> bool:
    return (
        profile.kind is ActionKind.READ
        and profile.workspace_effect is WorkspaceEffect.NONE
    )


class AgentLoop:
    # 初始化循环依赖：LLM provider、工具注册表、事件总线，可选权限/压缩/语义协作者与行为开关
    """驱动模型推理、工具调用和上下文更新，直到一次 Agent run 结束。"""

    def __init__(
        self,
        provider: LLMProvider,
        registry: ToolRegistry,
        bus: EventBus,
        *,
        permission_manager: PermissionManager | None = None,
        compactor: Compactor | None = None,
        compact_threshold: float = 0.80,
        session_id: str = "",
        semantics_tracker: ActionSemanticsTracker | None = None,
        parallel_reads: bool = True,
        verify_reminder: bool = True,
        verify_before_end: bool = True,
        task_registry: BackgroundTaskRegistry | None = None,
        loop_guard: RepetitionGuard | None = None,
        session_end_ritual: bool = False,
        workspace: Path | None = None,
        checkpoint_path: Path | None = None,
        tool_whitelist: list[str] | None = None,
    ) -> None:
        self._provider = provider
        self._registry = registry
        self._bus = bus
        self._permission_manager = permission_manager
        self._compactor = compactor
        self._compact_threshold = compact_threshold
        self._session_id = session_id
        # Action Semantics（Phase 3）：可选纯记录协作者，同 permission_manager/compactor 约定；
        # None 时零开销、零行为差异。tracker 只记录，不设阈值、不干预。
        self._semantics_tracker = semantics_tracker
        # act/verify 闭环：相邻只读段并行执行 + 写后验证提醒（判定均派生自语义层画像）
        self._parallel_reads = parallel_reads
        self._verify_reminder = verify_reminder
        # A2 终止前提醒：end_turn 且 run 内有未验证的结构化改动时注入一次并继续一步；
        # 实例级标记 = run 级一次性语义（AgentLoop 每 run 构造一次，同 SpawnAgentTool 配额模式）
        self._verify_before_end = verify_before_end
        self._end_verify_reminded = False
        # P1 完成推送：后台子代理注册表（None 时不注入，零行为差异）；类型见 TYPE_CHECKING
        self._task_registry = task_registry
        # doom-loop L1（P2 通用切口）：重复调用守卫（None 时不观察不注入，零行为差异）
        self._loop_guard = loop_guard
        # 会话结束仪式（D2）：end_turn 且 run 内有结构化改动时注入一次交接提醒；
        # 与 A2 同一 end_turn 分支、同一 run 最多一次、同样受剩余步数护栏约束
        self._session_end_ritual = session_end_ritual
        self._end_ritual_fired = False
        # workspace 传给权限层，避免把会话 workspace 内的绝对路径误判为越界。
        self._workspace = workspace
        # run_state.json 在审批前和每个工具结果后落盘，支持 Core 重启接管。
        self._checkpoint_path = checkpoint_path
        # skill 的工具白名单随检查点保存，恢复时不能意外扩大能力边界。
        self._tool_whitelist = list(tool_whitelist) if tool_whitelist is not None else None
        # 仅在本 run 内保留有限事实，供最后几轮回答核对真实工具结果。
        self._finalization_facts: dict[str, list[str]] = {
            "successful_mutations": [],
            "failed_actions": [],
            "denied_actions": [],
            "verification": [],
        }
        self._facts_revision = 0
        self._facts_injected_revision = -1

    # 驱动 plan→act→observe 循环直到上下文终止；CancelledError 向上传播
    async def run(self, context: ExecutionContext) -> None:
        # Runner 创建的 context 是 workspace 单一事实来源；旧的直接 loop 调用才借用构造参数
        if context.workspace_root is None:
            context.workspace_root = self._workspace
        elif (
            self._workspace is not None
            and context.workspace_root.resolve() != self._workspace.resolve()
        ):
            raise WorkspaceBindingError(
                "execution context workspace does not match the AgentLoop workspace"
            )
        while not context.is_done():
            context.step += 1
            # 保留最后一个 step 作为纯文本收尾；前一轮仍可完成最后一个必要工具动作。
            final_turn = context.step >= context.max_steps
            await self._bus.publish(
                StepStartedEvent(run_id=context.run_id, step=context.step, ts=_now())
            )

            # 完成推送（P1）：把已结束的后台子代理任务注入消息尾部，下一步模型直接看到，
            # 免去 agent_result 轮询；end_turn 时残留未消费任务不拦截终止（P1 边界）
            self._drain_subagent_notifications(context)

            # [plan] call LLM — API errors terminate the run
            try:
                response = await self._provider.chat(
                    messages=context.messages,
                    # Provider 未统一暴露 tool_choice 时，空 registry 是等价的最后一轮禁用工具。
                    tool_schemas=[] if final_turn else self._registry.tool_schemas(),
                    bus=self._bus,
                    run_id=context.run_id,
                    step=context.step,
                    system=context.system_prompt(),
                )
            except asyncio.CancelledError:
                context.mark_failed("cancelled")
                raise
            except Exception:
                logging.getLogger(__name__).exception(
                    "LLM call failed run_id=%s step=%d", context.run_id, context.step
                )
                context.mark_failed("llm_error")
                break

            # [observe] append assistant content blocks to context
            # thinking blocks must come first and be preserved verbatim for extended thinking mode
            blocks: list[dict[str, object]] = list(response.thinking_blocks)
            if response.text:
                blocks.append({"type": "text", "text": response.text})
            for tc in response.tool_calls:
                blocks.append(
                    {"type": "tool_use", "id": tc.id, "name": tc.name, "input": tc.input}
                )
            context.add_assistant_message(blocks)

            # [act] execute each requested tool; errors become tool results so loop continues
            if response.stop_reason == "tool_use":
                if final_turn:
                    # 最后一轮不执行模型仍生成的工具请求，先补齐消息结构再直接收尾。
                    for tc in response.tool_calls:
                        context.add_tool_result(
                            tc.id,
                            "Tool call skipped because this is the final turn; summarize instead.",
                            is_error=True,
                        )
                else:
                    self._persist_checkpoint(
                        context,
                        response.tool_calls,
                        phase="tool_calls",
                        execution_phase=ExecutionPhase.WAITING_PERMISSION,
                    )
                    crash_if("after_waiting_permission_saved")
                    write_ok, verified_after, doom_note = await self._execute_tool_calls(
                        context, response.tool_calls
                    )
                    # 写后验证提醒（act/verify 闭环）：本步有成功的结构化写且其后没有成功验证时，
                    # 向 tool_result 消息尾部注入一次提醒；验证口径复用语义层 is_verification
                    if self._verify_reminder and write_ok and not verified_after:
                        context.append_step_note(_VERIFY_REMINDER)
                    # 最后几轮才注入事实清单，避免把运行记录变成每步都重复的上下文噪音。
                    self._inject_finalization_facts(context)
                    # doom-loop L1 提醒：与写后提醒同路径注入（所有工具结果回填完毕后落尾）
                    if doom_note is not None:
                        context.append_step_note(doom_note)
            elif response.stop_reason == "max_tokens" and response.tool_calls:
                # Output token limit hit mid-tool-call; input is incomplete.
                # Add synthetic error results so the conversation stays balanced.
                # 语义记录刻意不覆盖此分支：工具从未真正执行，不计入失败链/副作用状态。
                for tc in response.tool_calls:
                    context.add_tool_result(
                        tc.id,
                        "Error: output token limit reached before this tool call finished. "
                        "Please break the task into smaller steps and try again.",
                        is_error=True,
                    )

            # 最后一轮无论模型 stop_reason 如何都只生成文本收尾，不再进入工具循环。
            if final_turn:
                context.result = response.text or (
                    "Final turn reached. No further tool calls were executed; "
                    "summarize verified work and state any remaining work."
                )
                context.mark_success()
            # Termination check — end_turn wins over max_steps if both hit on same step
            elif response.stop_reason == "end_turn":
                # 终止分支语义记录调用点（Recovery 未来在此消费 mutated_without_verify 做
                # A2 实时判定；Phase 3 仅记录触达事实，不产生任何行为差异）。
                if self._semantics_tracker is not None:
                    self._semantics_tracker.note_run_finishing()
                # A2 终止前提醒（act/verify 闭环收尾）：run 内有未验证的结构化改动时注入
                # 一次提醒并继续一步；防死循环靠三重边界——同一 run 最多触发一次（第二次
                # end_turn 即使仍 dirty 也放行终止，未验证事实由 tracker 快照与 eval 对账
                # 记录，不阻塞）、tracker 为 None（子代理）不触发、剩余步数不足 2（验证
                # 一步 + 收尾一步）不触发——避免把本可成功的 run 机械推进 exceeded_max_steps
                a2_fired = False
                if (
                    self._verify_before_end
                    and not self._end_verify_reminded
                    and context.step + 2 <= context.max_steps
                    and self._semantics_tracker is not None
                    and self._semantics_tracker.mutated_without_verify()
                ):
                    self._end_verify_reminded = True
                    a2_fired = True
                    log.info(
                        "end_turn deferred: unverified mutations remain, "
                        "run_id=%s step=%d",
                        context.run_id,
                        context.step,
                    )
                    context.append_step_note(_END_VERIFY_REMINDER)
                # 会话结束仪式（D2）：与 A2 同一 end_turn 分支接力——A2 刚触发过的这一步
                # 不再叠加仪式（验证一步、交接一步各自专注），下一次 end_turn 再触发；
                # 同一 run 一次 + 剩余步数 ≥2 + tracker 为 None（子代理）不触发
                ritual_fired = False
                if (
                    not a2_fired
                    and self._session_end_ritual
                    and not self._end_ritual_fired
                    and context.step + 2 <= context.max_steps
                    and self._semantics_tracker is not None
                    and self._semantics_tracker.has_structured_mutations()
                ):
                    self._end_ritual_fired = True
                    ritual_fired = True
                    log.info(
                        "end_turn deferred: session end ritual, run_id=%s step=%d",
                        context.run_id,
                        context.step,
                    )
                    context.append_step_note(_SESSION_END_RITUAL)
                if not a2_fired and not ritual_fired:
                    context.result = response.text or ""
                    context.mark_success()
            elif context.step >= context.max_steps:
                context.mark_failed("exceeded_max_steps")

            # 工具结果追加完毕（messages 末尾为 user）后检查压缩，仅在 run 继续时触发。
            # 两段阶梯 + 滞回见 compactor 模块 docstring；滞回用真实全量 usage：
            # 上次压缩锚点翻倍前不再触发，防止"每步都压缩"（OpenCode 文档记载的陷阱）
            if (
                not context.is_done()
                and response.stop_reason == "tool_use"
                and self._compactor is not None
                and self._compact_threshold > 0
                and response.usage is not None
                and response.usage.context_pct >= self._compact_threshold
            ):
                total_now = (
                    response.usage.input_tokens
                    + response.usage.cache_read_input_tokens
                    + response.usage.cache_creation_input_tokens
                )
                if (
                    context.last_compaction_total == 0
                    or total_now >= 2 * context.last_compaction_total
                ):
                    await self._compactor.compact(context, self._provider)

            await self._bus.publish(
                StepFinishedEvent(run_id=context.run_id, step=context.step, ts=_now())
            )

            self._persist_checkpoint(context, [], phase="step_finished")

    # 从持久化的同一步 tool_use 继续执行，不重新调用 LLM 重建请求
    async def resume_pending(
        self,
        context: ExecutionContext,
        pending_tool_calls: list[ToolCallBlock],
    ) -> None:
        """先执行 checkpoint 中未完成的工具，再进入正常模型循环。"""
        if pending_tool_calls:
            write_ok, verified_after, doom_note = await self._execute_tool_calls(
                context, pending_tool_calls
            )
            if self._verify_reminder and write_ok and not verified_after:
                context.append_step_note(_VERIFY_REMINDER)
            if doom_note is not None:
                context.append_step_note(doom_note)
            if context.is_done():
                return
            await self._bus.publish(
                StepFinishedEvent(run_id=context.run_id, step=context.step, ts=_now())
            )
            self._persist_checkpoint(context, [], phase="step_finished")
        await self.run(context)

    # 把 run 上下文和未完成工具写入检查点；未启用持久化时完全跳过
    def _persist_checkpoint(
        self,
        context: ExecutionContext,
        pending_tool_calls: list[ToolCallBlock],
        *,
        phase: str,
        execution_phase: ExecutionPhase | str | None = None,
        execution_result: dict[str, object] | None = None,
        permission_decision: str | None = None,
    ) -> None:
        """原子保存恢复所需状态，写盘失败不改变当前 run 的内存行为。"""
        if self._checkpoint_path is None:
            return
        try:
            write_run_checkpoint(
                self._checkpoint_path,
                context,
                pending_tool_calls,
                phase=phase,
                execution_phase=execution_phase,
                execution_result=execution_result,
                permission_decision=permission_decision,
                tool_whitelist=self._tool_whitelist,
            )
        except OSError:
            log.exception("cannot persist run checkpoint path=%s", self._checkpoint_path)

    # 把已完成未消费的后台子代理任务渲染为 <task-notification> 注入消息尾部；
    # drain 一次性语义保证同任务只通知一次，结果文本与 tool_result 同口径截断
    def _drain_subagent_notifications(self, context: ExecutionContext) -> None:
        if self._task_registry is None:
            return
        notifications = self._task_registry.drain_completed()
        if not notifications:
            return
        blocks = [
            "<task-notification>\n"
            f'Background subagent "{n.description}" (run_id={n.run_id}) '
            f"finished with status={n.status}.\n"
            f"Result: {truncate_tool_output(n.result)}\n"
            f"Retrieve the full result with agent_result(run_id='{n.run_id}') if needed.\n"
            "</task-notification>"
            for n in notifications
        ]
        context.append_step_note(
            "<system-reminder>\n" + "\n".join(blocks) + "\n</system-reminder>"
        )

    # 生成不含完整参数的事实目标，避免最终提示泄露大段内容或敏感载荷
    @staticmethod
    def _fact_target(tc: ToolCallBlock) -> str:
        raw = tc.input.get("path") or tc.input.get("command") or ""
        target = " ".join(str(raw).split())
        if len(target) > 120:
            target = target[:117] + "..."
        return f"{tc.name}{(': ' + target) if target else ''}"

    # 在本 run 的有限事实清单中追加去重条目并递增注入版本
    def _append_fact(self, kind: str, value: str) -> None:
        facts = self._finalization_facts[kind]
        if value in facts or len(facts) >= _MAX_FACTS_PER_KIND:
            return
        facts.append(value)
        self._facts_revision += 1

    # 根据真实工具结果记录成功写入、失败、控制拒绝和验证事实
    def _record_finalization_fact(self, tc: ToolCallBlock, result: ToolResult) -> None:
        target = self._fact_target(tc)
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
        profile = profile_action(tc.name, dict(tc.input))
        if profile.workspace_effect is WorkspaceEffect.DEFINITE:
            self._append_fact("successful_mutations", target)
        elif profile.is_verification:
            self._append_fact("verification", target)

    # 在预算接近耗尽时把本 run 事实注入上下文，要求最终回答与真实结果一致
    def _inject_finalization_facts(self, context: ExecutionContext) -> None:
        remaining = max(0, context.max_steps - context.step)
        if remaining > 3 or self._facts_revision == self._facts_injected_revision:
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
            values = self._finalization_facts[key]
            if not values:
                continue
            has_facts = True
            lines.append(f"{title}:")
            lines.extend(f"- {value}" for value in values)
        if not has_facts:
            return
        lines.append("Do not claim denied or failed actions occurred successfully.")
        context.append_step_note("\n".join(lines))
        self._facts_injected_revision = self._facts_revision

    # 单次工具调用：语义记录 started/finished（A1 挂载点）后执行并返回结果；
    # 不回填上下文、不抛异常（invoke_tool 已保证），取消信号除外
    async def _run_call(
        self,
        context: ExecutionContext,
        tc: ToolCallBlock,
        *,
        execution_phase_callback: Callable[[ExecutionPhase], Awaitable[None]] | None = None,
    ) -> ToolResult:
        # tracker 为 None 时完全跳过语义记录
        if self._semantics_tracker is not None:
            self._semantics_tracker.on_tool_started(tc.name, dict(tc.input), tc.id)
        result = await invoke_tool(
            self._registry, tc, self._bus, context.run_id,
            permission_manager=self._permission_manager,
            session_id=self._session_id,
            workspace=context.workspace_root,
            checkpoint_path=self._checkpoint_path,
            execution_phase_callback=execution_phase_callback,
        )
        if self._semantics_tracker is not None:
            self._semantics_tracker.on_tool_finished(
                tc.id,
                ok=not result.is_error,
                error_class=(
                    (result.error_type or "runtime_error") if result.is_error else None
                ),
            )
        self._record_finalization_fact(tc, result)
        return result

    # 执行本步全部工具调用：相邻只读段（语义层 READ+NONE）gather 并行、其余严格串行，
    # 结果与语义画像按原始顺序配对回填上下文。
    # 返回 (本步是否有成功的结构化写, 最后一次结构化写成功之后是否有成功的验证行为,
    # doom-loop 提醒文本)，后两者供写后验证提醒与 L1 提醒注入判定；
    # 写成功会重置 verified_after，验证成功（bash 判定口径）置 True。
    async def _execute_tool_calls(
        self, context: ExecutionContext, tool_calls: list[ToolCallBlock]
    ) -> tuple[bool, bool, str | None]:
        profiles = [profile_action(tc.name, dict(tc.input)) for tc in tool_calls]
        # doom-loop 观察（L1）：提交时按模型给定次序逐个观察，先于任何工具执行——
        # 与并行完成次序无关；_run_call 仅由本方法调用，观察时序与其提交时点严格等价
        doom_note: str | None = None
        if self._loop_guard is not None:
            notes = [
                note
                for note in (
                    self._loop_guard.observe(tc.name, dict(tc.input))
                    for tc in tool_calls
                )
                if note is not None
            ]
            if notes:
                doom_note = "\n".join(notes)
        results: list[ToolResult] = []
        i = 0
        while i < len(tool_calls):
            if (
                self._parallel_reads
                and self._checkpoint_path is None
                and _parallel_safe(profiles[i])
            ):
                # 只并行"连续"的纯读段：段内无写/黑盒调用，任意完成次序都安全；
                # 段外的写与读之间保持模型给定的先后，避免读写竞态
                j = i + 1
                while j < len(tool_calls) and _parallel_safe(profiles[j]):
                    j += 1
                results.extend(
                    await asyncio.gather(
                        *(self._run_call(context, tc) for tc in tool_calls[i:j])
                    )
                )
                i = j
            else:
                current_calls = tool_calls[i:]

                async def _save_phase(phase: ExecutionPhase) -> None:
                    self._persist_checkpoint(
                        context,
                        current_calls,
                        phase="tool_calls",
                        execution_phase=phase,
                    )

                if self._checkpoint_path is not None:
                    await _save_phase(ExecutionPhase.WAITING_PERMISSION)
                result = await self._run_call(
                    context,
                    tool_calls[i],
                    execution_phase_callback=(
                        _save_phase if self._checkpoint_path is not None else None
                    ),
                )
                results.append(result)
                if self._checkpoint_path is not None:
                    # 先保存结果再缩短 pending 列表，崩溃恢复可跳过已完成调用。
                    context.add_tool_result(
                        tool_calls[i].id,
                        truncate_tool_output(result.content),
                        is_error=result.is_error,
                    )
                    self._persist_checkpoint(
                        context,
                        current_calls,
                        phase="tool_calls",
                        execution_phase=ExecutionPhase.RESULT_SAVED,
                        execution_result={
                            "content": truncate_tool_output(result.content),
                            "is_error": result.is_error,
                            "error_type": result.error_type,
                        },
                    )
                    crash_if("after_tool_result_saved")
                    self._persist_checkpoint(
                        context,
                        tool_calls[i + 1 :],
                        phase="tool_calls" if i + 1 < len(tool_calls) else "step_finished",
                    )
                i += 1

        write_ok = False
        verified_after = False
        for profile, result in zip(profiles, results):
            if result.is_error:
                continue
            if profile.workspace_effect is WorkspaceEffect.DEFINITE:
                write_ok = True
                verified_after = False
            elif profile.is_verification:
                verified_after = True

        for tc, result in zip(tool_calls, results):
            # 超长工具输出在进入 messages 前按预算截断（8k 触发/4k 保留），
            # 与 session 读历史时的 truncate_tool_results 同口径
            if self._checkpoint_path is None:
                context.add_tool_result(
                    tc.id,
                    truncate_tool_output(result.content),
                    is_error=result.is_error,
                )
        return write_ok, verified_after, doom_note

