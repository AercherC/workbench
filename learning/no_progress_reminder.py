"""学习层实验 hook：识别连续相同的成功 exec 并只提醒一次。"""
from __future__ import annotations

import json
from dataclasses import dataclass
from itertools import groupby
from typing import Any

from nanobot.agent.hook import AgentHook, AgentHookContext, AgentRunHookContext

REMINDER_VERSION = "no-progress-reminder-v1"
REMINDER_TEXT = (
    "The last three tool actions ran the same command with identical output and added no new evidence. "
    "Reassess the latest test failure and choose a different, verifiable next action. "
    "Reuse the existing output instead of repeating unchanged diagnostics. "
    "Stay within the original task and budget."
)


@dataclass(frozen=True)
class _Action:
    """一次可纳入连续计数的成功 exec 结果。"""

    signature: tuple[str, str, str]
    call_id: str


def _signature(name: str, arguments: object, result: object) -> tuple[str, str, str] | None:
    """只排序 JSON 对象键；命令文本和完整工具结果保持原样比较。"""
    if name != "exec" or not isinstance(arguments, dict) or not isinstance(result, str):
        return None
    encoded_arguments = json.dumps(arguments, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return name, encoded_arguments, str(result)


def _action_from_context(context: AgentHookContext) -> _Action | None:
    """从已结束的单工具迭代读取成功 exec，不使用截断的 event detail。"""
    if len(context.tool_calls) != 1 or len(context.tool_results) != 1 or len(context.tool_events) != 1:
        return None
    call = context.tool_calls[0]
    result = context.tool_results[0]
    event = context.tool_events[0]
    if (
        event.get("name") != "exec"
        or event.get("status") != "ok"
        or bool(getattr(result, "is_error", False))
    ):
        return None
    signature = _signature(call.name, call.arguments, result)
    if signature is None:
        return None
    return _Action(signature=signature, call_id=call.id)


def _action_from_observations(observations: list[dict[str, Any]]) -> _Action | None:
    """把保存轨迹的一整个 iteration 转为同一套离线判定输入。"""
    if len(observations) != 1:
        return None
    observation = observations[0]
    if observation.get("status") != "tool.completed" or observation.get("error") is not None:
        return None
    signature = _signature(observation.get("name"), observation.get("arguments"), observation.get("result"))
    call_id = observation.get("tool_call_id")
    if signature is None or not isinstance(call_id, str):
        return None
    return _Action(signature=signature, call_id=call_id)


def observations_with_arguments(
    events: list[dict[str, Any]], observations: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """用完整 SDK dispatch 参数补全 observation；不以截断事件 detail 代替结果。"""
    arguments_by_call = {
        (event.get("iteration"), event.get("tool_call_id")): event["arguments"]
        for event in events
        if event.get("type") in {"tool.started", "tool.completed", "tool.failed"}
        and isinstance(event.get("arguments"), dict)
    }
    return [
        {
            **observation,
            "arguments": observation.get("arguments") or arguments_by_call.get(
                (observation.get("iteration"), observation.get("tool_call_id")),
            ),
        }
        for observation in observations
    ]


def _advance(
    previous: tuple[str, str, str] | None,
    consecutive: int,
    call_ids: list[str],
    action: _Action | None,
) -> tuple[tuple[str, str, str] | None, int, list[str]]:
    """推进或清空连续状态；触发证据仅保留当前连续段最后三次调用。"""
    if action is None:
        return None, 0, []
    if action.signature == previous:
        return action.signature, consecutive + 1, [*call_ids, action.call_id][-3:]
    return action.signature, 1, [action.call_id]


def analyze_observations(observations: list[dict[str, Any]]) -> dict[str, Any]:
    """按迭代连续性回放完整工具结果，返回重复调用数和首个提醒位置。"""
    previous: tuple[str, str, str] | None = None
    consecutive = 0
    call_ids: list[str] = []
    repeated_call_count = 0
    trigger_iteration: int | None = None
    trigger_call_ids: list[str] = []
    previous_iteration: int | None = None
    ordered = sorted(
        observations,
        key=lambda item: (
            item.get("iteration") is None,
            item.get("iteration") if isinstance(item.get("iteration"), int) else 0,
        ),
    )
    for iteration, group in groupby(ordered, key=lambda item: item.get("iteration")):
        batch = list(group)
        # observation 省略了无工具迭代；迭代编号有间隔时必须模拟线上hook的清空。
        if not isinstance(iteration, int) or (
            isinstance(previous_iteration, int) and iteration != previous_iteration + 1
        ):
            previous, consecutive, call_ids = None, 0, []
        previous_iteration = iteration if isinstance(iteration, int) else None
        action = _action_from_observations(batch)
        was_repeat = action is not None and action.signature == previous
        previous, consecutive, call_ids = _advance(previous, consecutive, call_ids, action)
        if was_repeat:
            repeated_call_count += 1
        if trigger_iteration is None and consecutive == 3:
            trigger_iteration = iteration if isinstance(iteration, int) else None
            trigger_call_ids = list(call_ids)
    return {
        "repeated_call_count": repeated_call_count,
        "trigger_iteration": trigger_iteration,
        "trigger_tool_call_ids": trigger_call_ids,
        "reminder_count": int(trigger_iteration is not None),
    }


class NoProgressReminderHook(AgentHook):
    """每 trial 独立保存连续 exec 状态，第三次后追加一次静态 user 提醒。"""

    def __init__(self) -> None:
        # hook 异常必须向 trial 暴露，避免 B 静默退化成 A。
        super().__init__(reraise=True)
        self._attached = False
        self._previous: tuple[str, str, str] | None = None
        self._consecutive = 0
        self._call_ids: list[str] = []
        self._reminded = False
        self.trigger_iteration: int | None = None
        self.trigger_tool_call_ids: list[str] = []

    @property
    def attached(self) -> bool:
        """供评测层确认 SDK 确实调用了该 trial 的 hook。"""
        return self._attached

    async def before_run(self, _context: AgentRunHookContext) -> None:
        """标记公开 SDK lifecycle hook 已接入本次运行。"""
        self._attached = True

    async def after_iteration(self, context: AgentHookContext) -> None:
        """仅在工具回复已写入 messages 后评估是否追加提醒。"""
        if self._reminded:
            return
        action = _action_from_context(context)
        self._previous, self._consecutive, self._call_ids = _advance(
            self._previous, self._consecutive, self._call_ids, action,
        )
        if self._consecutive == 3:
            context.messages.append({"role": "user", "content": REMINDER_TEXT})
            self._reminded = True
            self.trigger_iteration = context.iteration
            self.trigger_tool_call_ids = list(self._call_ids)

    def evidence(self) -> dict[str, Any]:
        """返回可随 trial 保存的触发摘要，不包含密钥或额外消息正文。"""
        return {
            "version": REMINDER_VERSION,
            "enabled": True,
            "reminder_count": int(self._reminded),
            "trigger_iteration": self.trigger_iteration,
            "trigger_tool_call_ids": list(self.trigger_tool_call_ids),
            "hook_attached": self._attached,
        }
