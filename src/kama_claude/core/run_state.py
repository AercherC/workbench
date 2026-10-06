"""
Agent run 检查点。

职责：在模型已经生成 tool_use、但工具尚未全部完成时保存可恢复状态，
让 Core 重启后的审批回复从原 tool_use 继续，而不是重新请求模型。
"""

from __future__ import annotations

import json
import os
from enum import StrEnum
from pathlib import Path
from typing import Any

from kama_claude.core.context import ExecutionContext
from kama_claude.core.llm.types import ToolCallBlock


class ExecutionPhase(StrEnum):
    """工具调用跨进程恢复所需的最小持久阶段。"""

    WAITING_PERMISSION = "waiting_permission"
    APPROVED = "approved"
    EXECUTING = "executing"
    RESULT_SAVED = "result_saved"


# 只有明确的 terminal status 才允许写入 terminal_finalized，避免 marker 单独宣告终态。
_TERMINAL_STATUSES = frozenset({"success", "failed"})


# 将阶段枚举或字符串统一转换为可写入 JSON 的值
def _phase_value(phase: ExecutionPhase | str | None) -> str | None:
    if phase is None:
        return None
    return phase.value if isinstance(phase, ExecutionPhase) else str(phase)


# 将当前 run 状态原子写入磁盘，保证审批请求引用的 checkpoint 可读
def write_run_checkpoint(
    path: Path,
    context: ExecutionContext,
    pending_tool_calls: list[ToolCallBlock],
    *,
    phase: str,
    execution_phase: ExecutionPhase | str | None = None,
    execution_result: dict[str, Any] | None = None,
    permission_decision: str | None = None,
    tool_whitelist: list[str] | None = None,
) -> None:
    """保存模型上下文、工具白名单、步骤号和未完成 tool_use 列表。"""
    normalized_execution_phase = _phase_value(execution_phase)
    pending_tool: dict[str, Any] | None = None
    if pending_tool_calls:
        current = pending_tool_calls[0]
        pending_tool = {
            "tool_use_id": current.id,
            "tool_name": current.name,
            "input": dict(current.input),
            "execution_phase": normalized_execution_phase,
            "permission_decision": permission_decision,
            "result": execution_result,
        }
    payload: dict[str, Any] = {
        "version": 1,
        "run_id": context.run_id,
        "goal": context.goal,
        "max_steps": context.max_steps,
        "model": context.model,
        "step": context.step,
        "status": context.status,
        "reason": context.reason,
        "result": context.result,
        "messages": context.messages,
        "session_notes": context.session_notes,
        "global_context": context.global_context,
        "project_context": context.project_context,
        # checkpoint 使用 session 同名字段，恢复时可审计 run 与 session 是否同根
        "workspace_path": (
            str(context.workspace_root) if context.workspace_root is not None else None
        ),
        "environment_context": context.environment_context,
        "system_prompt_override": context.system_prompt_override,
        "long_task_discipline": context.long_task_discipline,
        "tool_whitelist": list(tool_whitelist) if tool_whitelist is not None else None,
        "compaction_count": context.compaction_count,
        "last_compaction_total": context.last_compaction_total,
        "phase": phase,
        "execution_phase": normalized_execution_phase,
        # 新版本明确记录 run.finished 是否已完成，避免 step_finished 状态被永久遗漏。
        "terminal_finalized": False,
        "pending_tool": pending_tool,
        "pending_tool_calls": [
            {"id": call.id, "name": call.name, "input": dict(call.input)}
            for call in pending_tool_calls
        ],
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f".{path.name}.tmp")
    temp.write_text(json.dumps(payload, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(temp, path)


# 将已发布 run.finished 的事实原子写回 checkpoint，不触碰执行上下文和工具状态
def mark_run_finalized(path: Path) -> None:
    raw = read_run_checkpoint(path)
    if raw is None:
        raise OSError(f"run checkpoint is missing or invalid: {path}")
    if raw.get("status") not in _TERMINAL_STATUSES:
        raise OSError(
            f"cannot finalize non-terminal run status={raw.get('status')!r}: {path}"
        )
    if raw.get("terminal_finalized") is True:
        return
    raw["terminal_finalized"] = True
    temp = path.with_name(f".{path.name}.tmp")
    temp.write_text(json.dumps(raw, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(temp, path)


# 只更新现有检查点的工具执行阶段，供审批落盘后在执行前建立 APPROVED 事实
def write_execution_phase(
    path: Path,
    phase: ExecutionPhase,
    *,
    permission_decision: str | None = None,
) -> None:
    raw = read_run_checkpoint(path)
    if raw is None:
        raise OSError(f"run checkpoint is missing or invalid: {path}")
    raw["execution_phase"] = phase.value
    pending_tool = raw.get("pending_tool")
    if isinstance(pending_tool, dict):
        pending_tool["execution_phase"] = phase.value
        if permission_decision is not None:
            pending_tool["permission_decision"] = permission_decision
    temp = path.with_name(f".{path.name}.tmp")
    temp.write_text(json.dumps(raw, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(temp, path)


# 读取检查点中当前工具的执行阶段；旧检查点无该字段时返回 None
def read_execution_phase(raw: dict[str, Any]) -> ExecutionPhase | None:
    value = raw.get("execution_phase")
    pending_tool = raw.get("pending_tool")
    if value is None and isinstance(pending_tool, dict):
        value = pending_tool.get("execution_phase")
    if not isinstance(value, str):
        return None
    try:
        return ExecutionPhase(value)
    except ValueError:
        return None


# 扫描 sessions 根目录，返回仍需要审批或执行接管的 run_state 快照
def load_recoverable_run_states(root: Path) -> list[dict[str, Any]]:
    root = root.expanduser()
    if not root.is_dir():
        return []
    recovered: list[dict[str, Any]] = []
    for checkpoint_path in sorted(root.glob("sess-*/runs/*/run_state.json")):
        checkpoint = read_run_checkpoint(checkpoint_path)
        if checkpoint is None:
            continue
        # 取消或其他已结束 run 即使旧 marker 尚未写回，也不能再次进入工具恢复路径。
        if checkpoint.get("status") in _TERMINAL_STATUSES:
            continue
        phase = read_execution_phase(checkpoint)
        pending_tool = checkpoint.get("pending_tool")
        if phase not in (
            ExecutionPhase.WAITING_PERMISSION,
            ExecutionPhase.APPROVED,
            ExecutionPhase.EXECUTING,
            ExecutionPhase.RESULT_SAVED,
        ) or not isinstance(pending_tool, dict):
            continue
        tool_use_id = pending_tool.get("tool_use_id")
        tool_name = pending_tool.get("tool_name")
        params = pending_tool.get("input")
        if not isinstance(tool_use_id, str) or not isinstance(tool_name, str):
            continue
        if not isinstance(params, dict):
            params = {}
        recovered.append(
            {
                "checkpoint_path": str(checkpoint_path),
                "session_id": checkpoint_path.parent.parent.parent.name,
                "run_id": str(checkpoint["run_id"]),
                "tool_use_id": tool_use_id,
                "tool_name": tool_name,
                "params": dict(params),
                "execution_phase": phase.value,
                "permission_decision": pending_tool.get("permission_decision"),
            }
        )
    return recovered


# 扫描已完成但尚未确认终态事件的 run；严格排除所有仍有工具待执行的状态
def load_terminal_reconciliation_states(root: Path) -> list[dict[str, Any]]:
    root = root.expanduser()
    if not root.is_dir():
        return []
    candidates: list[dict[str, Any]] = []
    for checkpoint_path in sorted(root.glob("sess-*/runs/*/run_state.json")):
        checkpoint = read_run_checkpoint(checkpoint_path)
        if checkpoint is None or checkpoint.get("terminal_finalized") is True:
            continue
        # 终态 checkpoint 只负责补写丢失的 run.finished，不重新进入 AgentLoop。
        if checkpoint.get("status") not in _TERMINAL_STATUSES:
            continue
        if checkpoint.get("phase") not in {"step_finished", "run_failed"}:
            continue
        # 失败/取消终态可以保留 pending tool 作为 ambiguous outcome 证据；
        # success 若仍有 pending 则是不一致状态，不能替它补发终态事件。
        if checkpoint.get("pending_tool") is not None and checkpoint.get("status") == "success":
            continue
        candidates.append(
            {
                "checkpoint_path": str(checkpoint_path),
                "events_path": str(checkpoint_path.parent / "events.jsonl"),
                "session_id": checkpoint_path.parent.parent.parent.name,
                "run_id": str(checkpoint["run_id"]),
                "status": str(checkpoint.get("status")),
                "reason": checkpoint.get("reason"),
                "steps": int(checkpoint.get("step", 0)),
            }
        )
    return candidates


# 读取并校验最小检查点结构；损坏检查点返回 None 交给上层显式记录恢复失败
def read_run_checkpoint(path: Path) -> dict[str, Any] | None:
    """读取 run_state.json，拒绝非对象或缺少关键字段的数据。"""
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, json.JSONDecodeError):
        return None
    if not isinstance(raw, dict):
        return None
    required = ("run_id", "goal", "step", "messages", "pending_tool_calls")
    if any(key not in raw for key in required):
        return None
    if not isinstance(raw.get("messages"), list) or not isinstance(
        raw.get("pending_tool_calls"), list
    ):
        return None
    if not all(isinstance(message, dict) for message in raw["messages"]):
        return None
    return raw


# 将检查点中的工具调用恢复为内部 ToolCallBlock，并过滤不完整条目
def parse_pending_tool_calls(raw: object) -> list[ToolCallBlock]:
    """只还原具有 id/name/input 的 tool_use，避免损坏状态执行未知命令。"""
    if not isinstance(raw, list):
        return []
    calls: list[ToolCallBlock] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        tool_id = item.get("id")
        name = item.get("name")
        params = item.get("input")
        if isinstance(tool_id, str) and isinstance(name, str) and isinstance(params, dict):
            calls.append(ToolCallBlock(id=tool_id, name=name, input=dict(params)))
    return calls
