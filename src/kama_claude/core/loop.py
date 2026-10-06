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
from kama_claude.core.cancellation import CancellationAuthority
from kama_claude.core.compact.budget import truncate_tool_output
from kama_claude.core.completion_reminders import (
    _END_VERIFY_REMINDER as _END_VERIFY_REMINDER,
)
from kama_claude.core.completion_reminders import (
    _SESSION_END_RITUAL as _SESSION_END_RITUAL,
)
from kama_claude.core.completion_reminders import (
    _VERIFIED_CHANGES_CLOSEOUT as _VERIFIED_CHANGES_CLOSEOUT,
)
from kama_claude.core.completion_reminders import CompletionReminders
from kama_claude.core.context import ExecutionContext
from kama_claude.core.events.bus import EventBus
from kama_claude.core.finalization_facts import FinalizationFacts
from kama_claude.core.llm.base import LLMProvider
from kama_claude.core.llm.response_contract import response_content_blocks
from kama_claude.core.llm.response_contract import (
    validate_llm_response as _validate_llm_response,
)
from kama_claude.core.llm.types import ToolCallBlock
from kama_claude.core.run_state import ExecutionPhase, write_run_checkpoint
from kama_claude.core.test_faults import crash_if
from kama_claude.core.tools.base import ToolResult
from kama_claude.core.tools.invocation import invoke_tool
from kama_claude.core.tools.registry import ToolRegistry
from kama_claude.core.tools.workspace import WorkspaceBindingError

# 通过同名别名保留三段提醒常量的历史导入路径。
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
        cancellation: CancellationAuthority | None = None,
    ) -> None:
        self._provider = provider
        self._registry = registry
        self._bus = bus
        self._permission_manager = permission_manager
        # 每个 AgentLoop 只绑定当前 run 的取消事实，不影响同 session 的其他 run。
        self._cancellation = cancellation or CancellationAuthority()
        self._compactor = compactor
        self._compact_threshold = compact_threshold
        self._session_id = session_id
        # Action Semantics（Phase 3）：可选纯记录协作者，同 permission_manager/compactor 约定；
        # None 时零开销、零行为差异。tracker 只记录，不设阈值、不干预。
        self._semantics_tracker = semantics_tracker
        # act/verify 闭环：相邻只读段并行执行 + 写后验证提醒（判定均派生自语义层画像）
        self._parallel_reads = parallel_reads
        self._verify_reminder = verify_reminder
        # 每个 AgentLoop 独立持有收尾提醒组件，策略状态不会跨 run 或实例共享。
        self._completion_reminders = CompletionReminders(
            verify_before_end=verify_before_end,
            session_end_ritual=session_end_ritual,
        )
        # P1 完成推送：后台子代理注册表（None 时不注入，零行为差异）；类型见 TYPE_CHECKING
        self._task_registry = task_registry
        # doom-loop L1（P2 通用切口）：重复调用守卫（None 时不观察不注入，零行为差异）
        self._loop_guard = loop_guard
        # workspace 传给权限层，避免把会话 workspace 内的绝对路径误判为越界。
        self._workspace = workspace
        # run_state.json 在审批前和每个工具结果后落盘，支持 Core 重启接管。
        self._checkpoint_path = checkpoint_path
        # skill 的工具白名单随检查点保存，恢复时不能意外扩大能力边界。
        self._tool_whitelist = list(tool_whitelist) if tool_whitelist is not None else None
        # 每个 AgentLoop 独立保存本 run 的真实工具事实。
        self._finalization_facts = FinalizationFacts()

    # 取消一旦权威生效，所有后续消息、工具结果和终态提交都必须停止
    def _raise_if_cancelled(self, context: ExecutionContext) -> None:
        if self._cancellation.may_commit():
            return
        context.mark_failed("cancelled")
        raise asyncio.CancelledError()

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
            self._raise_if_cancelled(context)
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
                self._cancellation.accept()
                context.mark_failed("cancelled")
                raise
            except Exception:
                logging.getLogger(__name__).exception(
                    "LLM call failed run_id=%s step=%d", context.run_id, context.step
                )
                context.mark_failed("llm_error")
                self._persist_checkpoint(context, [], phase="run_failed")
                break

            self._raise_if_cancelled(context)

            try:
                _validate_llm_response(response)
            except ValueError as exc:
                log.warning(
                    "invalid LLM response run_id=%s step=%d: %s",
                    context.run_id,
                    context.step,
                    exc,
                )
                context.mark_failed("invalid_llm_response")
                self._persist_checkpoint(context, [], phase="run_failed")
                break

            # [observe] append assistant content blocks to context
            # thinking blocks must come first and be preserved verbatim for extended thinking mode
            context.add_assistant_message(response_content_blocks(response))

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
                    self._raise_if_cancelled(context)
                    self._persist_checkpoint(
                        context,
                        response.tool_calls,
                        phase="tool_calls",
                        execution_phase=ExecutionPhase.WAITING_PERMISSION,
                    )
                    crash_if("after_waiting_permission_saved")
                    self._raise_if_cancelled(context)
                    write_ok, verified_after, doom_note = await self._execute_tool_calls(
                        context, response.tool_calls
                    )
                    self._completion_reminders.after_tools(context, write_ok, verified_after)
                    # 写后验证提醒（act/verify 闭环）：本步有成功的结构化写且其后没有成功验证时，
                    # 向 tool_result 消息尾部注入一次提醒；验证口径复用语义层 is_verification
                    if self._verify_reminder and write_ok and not verified_after:
                        context.append_step_note(_VERIFY_REMINDER)
                    # 最后几轮才注入事实清单，避免把运行记录变成每步都重复的上下文噪音。
                    self._finalization_facts.inject(context)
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
                self._raise_if_cancelled(context)
                context.result = response.text or (
                    "Final turn reached. No further tool calls were executed; "
                    "summarize verified work and state any remaining work."
                )
                if self._forced_final_has_pending_action(response.tool_calls):
                    # synthetic tool_result 只保持消息协议平衡；未 dispatch 的请求不能形成成功事实。
                    context.mark_failed("max_steps_incomplete")
                else:
                    context.mark_success()
            # Termination check — end_turn wins over max_steps if both hit on same step
            elif response.stop_reason == "end_turn":
                # 终止分支语义记录调用点（Recovery 未来在此消费 mutated_without_verify 做
                # A2 实时判定；Phase 3 仅记录触达事实，不产生任何行为差异）。
                if self._semantics_tracker is not None:
                    self._semantics_tracker.note_run_finishing()
                # 收尾组件按 A2 优先、D2 接力决定是否延后；Loop 保留终态提交与取消权限。
                if not self._completion_reminders.before_end_turn(
                    context, self._semantics_tracker
                ):
                    self._raise_if_cancelled(context)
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
            self._completion_reminders.after_tools(context, write_ok, verified_after)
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

    # 判断 forced-final 的未执行请求是否仍代表未完成 mutation 或 verification。
    def _forced_final_has_pending_action(self, tool_calls: list[ToolCallBlock]) -> bool:
        profiles = [profile_action(tc.name, dict(tc.input)) for tc in tool_calls]
        if any(profile.workspace_effect is WorkspaceEffect.DEFINITE for profile in profiles):
            return True
        if not any(profile.is_verification for profile in profiles):
            return False
        if self._semantics_tracker is not None:
            return self._semantics_tracker.mutated_without_verify()
        # 子代理可能未挂 Tracker；已有真实成功 mutation 事实仍不能被 synthetic result
        # 当作完成验证，保守阻止 clean success。
        return self._finalization_facts.has_unverified_mutation()

    # 单次工具调用：语义记录 started/finished（A1 挂载点）后执行并返回结果；
    # 不回填上下文、不抛异常（invoke_tool 已保证），取消信号除外
    async def _run_call(
        self,
        context: ExecutionContext,
        tc: ToolCallBlock,
        *,
        execution_phase_callback: Callable[[ExecutionPhase], Awaitable[None]] | None = None,
    ) -> ToolResult:
        self._raise_if_cancelled(context)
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
        self._raise_if_cancelled(context)
        if self._semantics_tracker is not None:
            self._semantics_tracker.on_tool_finished(
                tc.id,
                ok=not result.is_error,
                error_class=(
                    (result.error_type or "runtime_error") if result.is_error else None
                ),
                workspace_changes=result.workspace_changes,
            )
        self._finalization_facts.record(tc, result)
        return result

    # 执行本步全部工具调用：相邻只读段（语义层 READ+NONE）gather 并行、其余严格串行，
    # 结果与语义画像按原始顺序配对回填上下文。
    # 返回 (本步是否观察到实际工作区变更, 最新变更后是否验证成功, doom-loop 提醒文本)；
    # 变更依据结构化写结果或 Bash 文件状态差异，不解析命令文本。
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
            self._raise_if_cancelled(context)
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
                self._raise_if_cancelled(context)
                results.append(result)
                if self._checkpoint_path is not None:
                    # 先保存结果再缩短 pending 列表，崩溃恢复可跳过已完成调用。
                    self._raise_if_cancelled(context)
                    context.add_tool_result(
                        tool_calls[i].id,
                        truncate_tool_output(result.content),
                        is_error=result.is_error,
                    )
                    # 测试专用 W5 故障点：ToolResult 已进入内存 context，但 RESULT_SAVED 尚未提交。
                    crash_if("after_tool_result_context_before_checkpoint")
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
            if result.workspace_changes:
                # 仅用 BashTool 观测到的 workspace 状态变化更新改动事实，不解析命令文本。
                write_ok = True
                verified_after = False
                continue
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
                self._raise_if_cancelled(context)
                context.add_tool_result(
                    tc.id,
                    truncate_tool_output(result.content),
                    is_error=result.is_error,
                )
        return write_ok, verified_after, doom_note

