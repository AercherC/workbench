"""
后台子任务注册表。

职责：跨 run 跟踪子 Agent 的异步任务、描述、结果和异常；并提供
drain_completed —— 一次性取走"已完成且未消费"的任务，供 AgentLoop 在
下一步 LLM 调用前注入 <task-notification>（P1 完成推送，注入而非轮询，
对齐 OpenCode synthetic 注入 / Claude Code task-notification 语义）。
架构位置：位于 Agent 扩展编排层，为主执行循环提供角色、计划、委派或提示词能力。
主要流程：spawn 时登记任务与描述，查询时返回状态，完成后保留结果供主 Agent
经 agent_result 获取；通知经 drain_completed 一次性消费，与查询路径互不影响。
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass

from kama_claude.core.context import ExecutionContext


@dataclass(frozen=True)
class CompletedNotification:
    """一条已完成、待注入父循环的后台任务通知（task-notification 的数据部分）。"""

    run_id: str
    description: str
    # "success" | "failed" | "cancelled"
    status: str
    # 成功时为子代理最终文本；失败/取消时为原因说明
    result: str


# 管理后台 subagent 任务的生命周期：注册、查询、批量取消、完成通知一次性消费
class BackgroundTaskRegistry:
    """跨步骤跟踪后台子 Agent 任务的状态和结果。"""

    def __init__(self) -> None:
        self._tasks: dict[str, tuple[asyncio.Task[None], ExecutionContext]] = {}
        self._descriptions: dict[str, str] = {}
        self._consumed: set[str] = set()

    # 注册一个后台任务及其执行上下文与展示描述
    def register(
        self,
        run_id: str,
        task: asyncio.Task[None],
        context: ExecutionContext,
        description: str = "",
    ) -> None:
        self._tasks[run_id] = (task, context)
        self._descriptions[run_id] = description

    # 查询后台任务及其上下文；不存在时返回 None
    def get(self, run_id: str) -> tuple[asyncio.Task[None], ExecutionContext] | None:
        return self._tasks.get(run_id)

    # 一次性取走所有已完成且未消费的任务并标记已消费（同任务绝不重复通知）
    def drain_completed(self) -> list[CompletedNotification]:
        out: list[CompletedNotification] = []
        for run_id, (task, context) in self._tasks.items():
            if run_id in self._consumed or not task.done():
                continue
            self._consumed.add(run_id)
            description = self._descriptions.get(run_id, "")
            if task.cancelled():
                out.append(
                    CompletedNotification(
                        run_id, description, "cancelled", "Subagent was cancelled."
                    )
                )
                continue
            exc = task.exception()
            if exc is not None:
                out.append(
                    CompletedNotification(
                        run_id, description, "failed", f"Subagent raised an exception: {exc}"
                    )
                )
                continue
            if context.status != "success":
                detail = context.result or (
                    f"Subagent failed (status={context.status}, reason={context.reason})"
                )
                out.append(CompletedNotification(run_id, description, "failed", detail))
                continue
            out.append(
                CompletedNotification(
                    run_id,
                    description,
                    "success",
                    context.result or "Subagent completed with no text result.",
                )
            )
        return out


__all__ = ["BackgroundTaskRegistry", "CompletedNotification"]
