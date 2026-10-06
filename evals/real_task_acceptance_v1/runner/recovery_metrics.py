"""从真实 Agent 事件流推导 Phase 6G 的保守 Recovery 观察字段。

本模块只属于 Eval 层。它不向 Runtime 注入提示、不修改事件，也不把普通成功调用
推断成 formal Recovery；缺少结构化证据时返回空值或保守的 False。
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from typing import Any

_CONTROL_FAILURES = frozenset(
    {
        "permission_denied",
        "permission_timeout",
        "permission_cancelled",
        "permission_interrupted",
        "policy_denied",
        "user_cancelled",
        "workspace_boundary",
    }
)
_EVIDENCE_TOOLS = frozenset({"read_file", "list_dir", "glob", "grep"})
_HELP_MARKERS = ("--help", " -h", " help", "usage", "cat ", "sed ", "grep ", "rg ")


def _normalized_message(value: object) -> str:
    """压缩错误文本的偶然空白，保留足够内容用于同一失败签名比较。"""

    text = re.sub(r"\s+", " ", str(value or "")).strip()
    return text[:240]


def _failure_signature(event: Mapping[str, Any]) -> str:
    """用 Runtime 已提供的工具名、错误类和错误文本形成可复核签名。"""

    return "|".join(
        (
            str(event.get("tool_name", "")),
            str(event.get("error_class", "")),
            _normalized_message(event.get("error_message", "")),
        )
    )


def _is_control_failure(event: Mapping[str, Any]) -> bool:
    """权限/策略拒绝属于控制面结果，不纳入执行失败 Recovery 统计。"""

    return str(event.get("error_class", "")) in _CONTROL_FAILURES


def _is_evidence_action(tool_name: str, params: Mapping[str, Any]) -> bool:
    """判断失败后动作是否是在获取 README、源码、帮助或工作区状态证据。"""

    if tool_name in _EVIDENCE_TOOLS:
        return True
    if tool_name != "bash":
        return False
    command = str(params.get("command", "")).lower()
    return any(marker in f" {command}" for marker in _HELP_MARKERS)


def derive_recovery_metrics(events: Iterable[Mapping[str, Any]]) -> dict[str, Any]:
    """从结构化事件推导 Phase 6G 字段；formal Recovery 只认 recovered grant。

    这里的 ``ACTION_CHANGED_AFTER_FAILURE`` 不把同一工具、同一参数的再次调用算作
    改变；``FORMAL_RECOVERY`` 则只由 PermissionManager 在 Core 重启接管后写出的
    ``permission.granted(reason=recovered)`` 证据触发。
    """

    event_list = [event for event in events if isinstance(event, Mapping)]
    current_step: int | None = None
    first_failure_index: int | None = None
    first_failure_step: int | None = None
    first_failure_signature: str | None = None
    first_failure_action: tuple[str, dict[str, Any]] | None = None
    first_following_failure: str | None = None
    formal_count = 0
    action_changed = False
    evidence_after_failure = False
    post_failure_progress = False
    repeated_current = 0
    repeated_max = 0
    previous_signature: str | None = None
    failed_call_ids: set[str] = set()
    pending_calls: dict[str, tuple[str, dict[str, Any]]] = {}
    final_task_result: str | None = None

    for index, event in enumerate(event_list):
        event_type = event.get("type")
        if event_type in {"step.started", "step.finished"}:
            raw_step = event.get("step")
            if type(raw_step) is int:
                current_step = raw_step
        if event_type == "run.finished":
            status = event.get("status")
            final_task_result = str(status) if status is not None else None
        if event_type == "permission.granted" and event.get("reason") == "recovered":
            formal_count += 1
        if event_type == "tool.call_started":
            tool_name = str(event.get("tool_name", ""))
            params = (
                dict(event.get("params") or {}) if isinstance(event.get("params"), Mapping) else {}
            )
            call_id = str(event.get("tool_use_id") or f"start:{index}")
            pending_calls[call_id] = (tool_name, params)
            if first_failure_index is not None:
                if first_failure_action != (tool_name, params):
                    action_changed = True
                if _is_evidence_action(tool_name, params):
                    evidence_after_failure = True
            continue
        if event_type == "tool.call_failed":
            if _is_control_failure(event):
                continue
            call_id = str(event.get("tool_use_id") or f"failure:{index}")
            if call_id in failed_call_ids:
                continue
            failed_call_ids.add(call_id)
            signature = _failure_signature(event)
            if first_failure_index is None:
                first_failure_index = index
                first_failure_step = current_step
                first_failure_signature = signature
                pending = pending_calls.get(call_id)
                if pending is not None:
                    first_failure_action = pending
            elif first_following_failure is None:
                first_following_failure = signature
            if signature == previous_signature:
                repeated_current += 1
            else:
                repeated_current = 1
                previous_signature = signature
            repeated_max = max(repeated_max, repeated_current)
            continue
        if event_type == "tool.call_finished" and first_failure_index is not None:
            call_id = str(event.get("tool_use_id") or f"finish:{index}")
            if index > first_failure_index:
                post_failure_progress = True

    recovery_triggered = formal_count > 0
    self_correction = action_changed and not recovery_triggered
    recovery_helpful = bool(action_changed and post_failure_progress)
    return {
        "RECOVERY_TRIGGERED": recovery_triggered,
        # 既有 collector 已有小写 recovery_count（Observer 正向诊断）；避免只因大小写
        # 不同就在 Windows PowerShell JSON 解析时形成重复键，这里使用明确的 formal 名称。
        "FORMAL_RECOVERY_COUNT": formal_count,
        "FIRST_FAILURE_STEP": first_failure_step,
        "FAILURE_SIGNATURE_BEFORE": first_failure_signature,
        "FAILURE_SIGNATURE_AFTER": first_following_failure,
        "REPEATED_IDENTICAL_FAILURE_COUNT": repeated_max,
        "EVIDENCE_GATHERING_AFTER_FAILURE": evidence_after_failure,
        "ACTION_CHANGED_AFTER_FAILURE": action_changed,
        "POST_FAILURE_PROGRESS": post_failure_progress,
        "SELF_CORRECTION": self_correction,
        "FORMAL_RECOVERY": "TRIGGERED" if recovery_triggered else "NOT_EXERCISED",
        "RECOVERY_HELPFUL": recovery_helpful,
        "FINAL_TASK_RESULT": final_task_result,
    }


__all__ = ["derive_recovery_metrics"]
