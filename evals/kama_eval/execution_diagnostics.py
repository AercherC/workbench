"""
评测执行诊断与截止事实。

本模块只记录评测所需的安全执行事实，不复制 prompt、模型正文、工具参数或工具输出。
它把 worker、Agent step、provider 等待、tool 执行和外部 grader 放在同一份可追溯的
JSONL 证据中；完整 events.jsonl 仍由既有运行产物按原协议保存。
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import shutil
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from kama_claude.core.events.bus import EventBus

DIAGNOSTICS_SCHEMA_VERSION = 2
DEFAULT_HEARTBEAT_INTERVAL_SECONDS = 1.0
_TOKEN_USAGE_FIELD_MAP = {
    "input_tokens": "input_tokens",
    "output_tokens": "output_tokens",
    "cache_read_tokens": "cache_read_input_tokens",
    "cache_creation_tokens": "cache_creation_input_tokens",
}
_SENSITIVE_ASSIGNMENT_RE = re.compile(
    r"(?i)\b(api[_-]?key|authorization|bearer|token|secret|password)\b\s*[:=]\s*[^\s,;]+"
)
_TOKEN_RE = re.compile(r"\b(?:sk|rk|key)-[A-Za-z0-9_-]{12,}\b")


# 生成诊断记录使用的 UTC 墙钟时间
def _now() -> str:
    return datetime.now(UTC).isoformat()


# 把单调时钟值压缩到稳定的小数位，避免诊断文件出现无意义噪声
def _clock(value: float | None) -> float | None:
    return round(value, 6) if value is not None else None


# 将对象转换为安全的短类别，绝不把异常文本或原始参数写入诊断记录
def _safe_category(value: object) -> str:
    if value is None:
        return "unknown"
    return type(value).__name__.lower()


# 将异常或 stderr 压缩为有限、脱敏的诊断文本，避免结果产物携带凭据或长正文
def safe_diagnostic_text(value: object, *, limit: int = 512) -> str:
    text = str(value).replace("\x00", " ").strip()
    text = _SENSITIVE_ASSIGNMENT_RE.sub(lambda match: f"{match.group(1)}=<redacted>", text)
    text = _TOKEN_RE.sub("<redacted>", text)
    return text[:limit]


# 只保留 stderr 的尾部有限窗口，保留 traceback 末端的直接异常类型与消息
def safe_stderr_tail(value: bytes | str, *, limit: int = 2048) -> str:
    text = value.decode("utf-8", errors="replace") if isinstance(value, bytes) else value
    safe = safe_diagnostic_text(text, limit=max(limit, len(text)))
    return safe[-limit:]


# 仅保留 bash 命令的稳定类别和不可逆摘要，不保留命令文本
def safe_command_metadata(params: object) -> dict[str, str]:
    if not isinstance(params, dict):
        return {}
    command = params.get("command")
    if not isinstance(command, str):
        return {}
    lowered = command.lower()
    if any(word in lowered for word in ("pytest", "unittest", "ruff", "mypy", "test ")):
        category = "test"
    elif any(word in lowered for word in ("git ", "git\t")):
        category = "vcs"
    elif any(word in lowered for word in ("python", "pip ", "uv ")):
        category = "python"
    elif any(word in lowered for word in (">", "tee ", "mv ", "cp ", "rm ", "mkdir ")):
        category = "write_or_process"
    elif any(
        word in lowered for word in ("cat ", "head ", "tail ", "grep ", "find ", "ls ", "pwd")
    ):
        category = "read_or_search"
    else:
        category = "other"
    return {
        "command_category": category,
        "command_fingerprint": hashlib.sha256(command.encode("utf-8")).hexdigest()[:16],
    }


# 按事件类型映射安全诊断阶段，不读取事件中的正文和参数
def _event_phase(event_type: str) -> str:
    if event_type.startswith("tool.call_"):
        return "tool"
    if event_type.startswith("llm."):
        return "provider"
    if event_type.startswith("step."):
        return "agent_step"
    if event_type.startswith("run."):
        return "agent"
    if event_type.startswith("permission."):
        return "agent"
    return "agent"


# 只投影用量事件中的非负整数，避免归档 prompt、响应正文或其他原始字段
def _safe_token_usage(raw: dict[str, Any]) -> dict[str, int | bool]:
    usage: dict[str, int | bool] = {}
    complete = True
    for output_key, source_key in _TOKEN_USAGE_FIELD_MAP.items():
        value = raw.get(source_key)
        if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
            usage[output_key] = value
        else:
            complete = False
    usage["token_usage_complete"] = complete
    return usage


# 从原始事件生成兼容旧 worker 的安全活动骨架
def safe_event_record(raw: dict[str, Any]) -> dict[str, Any]:
    event_type = str(raw.get("type", "unknown"))
    record: dict[str, Any] = {
        "schema_version": DIAGNOSTICS_SCHEMA_VERSION,
        "record_type": "activity",
        "phase": _event_phase(event_type),
        "event": event_type,
        "outcome": "OBSERVED",
        "monotonic_start": None,
        "monotonic_end": None,
        "duration_seconds": None,
        "wall_ts": raw.get("ts") if isinstance(raw.get("ts"), str) else None,
    }
    for key in ("run_id", "step", "tool_name"):
        value = raw.get(key)
        if isinstance(value, (str, int)):
            record[key] = value
    if event_type == "tool.call_started":
        record.update(safe_command_metadata(raw.get("params")))
    if event_type == "tool.call_failed" and isinstance(raw.get("error_class"), str):
        record["error_class"] = raw["error_class"]
    if event_type in {"tool.call_finished", "tool.call_failed"}:
        exit_code = raw.get("exit_code")
        if isinstance(exit_code, int):
            record["exit_code"] = exit_code
    if event_type == "run.finished":
        status = raw.get("status")
        reason = raw.get("reason")
        steps = raw.get("steps")
        if isinstance(status, str):
            record["status"] = safe_diagnostic_text(status, limit=64)
        if isinstance(reason, str):
            record["reason"] = safe_diagnostic_text(reason, limit=128)
        if isinstance(steps, int) and not isinstance(steps, bool):
            record["steps"] = steps
    if event_type == "llm.usage":
        record.update(_safe_token_usage(raw))
    return record


# 读取安全诊断 JSONL，坏行只影响诊断而不阻断评测结果
def load_diagnostic_records(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        return []
    records: list[dict[str, Any]] = []
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return records
    for line in lines:
        try:
            value = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(value, dict):
            records.append(value)
    return records


# 从 worker workspace 提取 run.finished 与 durable checkpoint 的最小终态事实
def collect_worker_lifecycle(
    workspace: Path, *, session_root: Path | None = None
) -> dict[str, Any]:
    session_root = session_root or workspace / ".eval_sessions"
    run_finished: list[dict[str, Any]] = []
    for events_path in sorted(session_root.glob("*/runs/*/events.jsonl")):
        try:
            lines = events_path.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        for line in lines:
            try:
                raw = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not isinstance(raw, dict) or raw.get("type") != "run.finished":
                continue
            record: dict[str, Any] = {}
            for key in ("run_id", "status", "reason"):
                value = raw.get(key)
                if isinstance(value, str):
                    record[key] = safe_diagnostic_text(value, limit=128)
            steps = raw.get("steps")
            if isinstance(steps, int) and not isinstance(steps, bool):
                record["steps"] = steps
            run_finished.append(record)

    checkpoints: list[dict[str, Any]] = []
    for checkpoint_path in sorted(session_root.glob("*/runs/*/run_state.json")):
        try:
            raw = json.loads(checkpoint_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if not isinstance(raw, dict):
            continue
        record = {}
        for key in ("run_id", "status", "reason", "phase"):
            value = raw.get(key)
            if isinstance(value, str):
                record[key] = safe_diagnostic_text(value, limit=128)
        step = raw.get("step")
        if isinstance(step, int) and not isinstance(step, bool):
            record["step"] = step
        terminal_finalized = raw.get("terminal_finalized")
        if isinstance(terminal_finalized, bool):
            record["terminal_finalized"] = terminal_finalized
        checkpoints.append(record)
    return {
        "run_finished_seen": bool(run_finished),
        "run_finished": run_finished,
        "checkpoints": checkpoints,
    }


# 读取控制目录中的 worker 安全退出 marker；损坏 marker 退化为空对象
def read_worker_exit_marker(control_dir: Path) -> dict[str, Any]:
    marker_path = control_dir / ".eval_worker_exit.json"
    try:
        payload = json.loads(marker_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return payload if isinstance(payload, dict) else {}


# 对诊断文件做只读聚合，返回阶段、最后活动和未闭合阶段事实
def summarize_diagnostics(path: Path) -> dict[str, Any]:
    records = load_diagnostic_records(path)
    active: dict[str, dict[str, Any]] = {}
    phase_outcomes: dict[str, list[str]] = {}
    last_activity: dict[str, Any] | None = None
    for record in records:
        record_type = record.get("record_type")
        phase = record.get("phase")
        phase_id = record.get("phase_id")
        if isinstance(phase, str):
            outcome = record.get("outcome")
            if isinstance(outcome, str) and record_type == "phase.finished":
                phase_outcomes.setdefault(phase, []).append(outcome)
            if record_type == "phase.started" and isinstance(phase_id, str):
                active[phase_id] = record
            elif record_type == "phase.finished" and isinstance(phase_id, str):
                active.pop(phase_id, None)
        if record_type in {"activity", "heartbeat"}:
            candidate = record.get("last_activity") if record_type == "heartbeat" else record
            if isinstance(candidate, dict):
                last_activity = candidate
            elif record_type == "activity":
                last_activity = record
    provider_outcomes = phase_outcomes.get("provider", [])
    tool_outcomes = phase_outcomes.get("tool", [])
    evaluation_limits = [
        record for record in records if record.get("record_type") == "evaluation.limit"
    ]
    evaluation_limit = evaluation_limits[-1] if evaluation_limits else None
    provider_waiting = any(item.get("phase") == "provider" for item in active.values())
    usage_totals = {key: 0 for key in _TOKEN_USAGE_FIELD_MAP}
    provider_response_count = 0
    usage_complete = True
    for record in records:
        if record.get("event") != "llm.usage":
            continue
        provider_response_count += 1
        for key in usage_totals:
            value = record.get(key)
            if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
                usage_totals[key] += value
            else:
                usage_complete = False
        if record.get("token_usage_complete") is not True:
            usage_complete = False
    token_usage = {
        **usage_totals,
        "provider_response_count": provider_response_count,
        "pending_provider_response": provider_waiting,
        "token_usage_complete": bool(
            provider_response_count > 0 and usage_complete and not provider_waiting
        ),
    }
    return {
        "record_count": len(records),
        "last_activity": last_activity,
        "active_phases": list(active.values()),
        "phase_outcomes": phase_outcomes,
        "provider_outcomes": provider_outcomes,
        "tool_outcomes": tool_outcomes,
        "provider_waiting": provider_waiting,
        "tool_waiting": bool(any(item.get("phase") == "tool" for item in active.values())),
        "token_usage": token_usage,
        "evaluation_limit": evaluation_limit,
    }


# 将父进程或 grader 的阶段事实安全追加到既有诊断文件
def append_phase_record(
    path: Path,
    *,
    phase: str,
    outcome: str,
    started: float,
    ended: float,
    clock_domain: str,
    extra: dict[str, Any] | None = None,
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    record: dict[str, Any] = {
        "schema_version": DIAGNOSTICS_SCHEMA_VERSION,
        "record_type": "phase.finished",
        "phase": phase,
        "phase_id": f"{phase}:external:{time.time_ns()}",
        "outcome": outcome,
        "monotonic_start": _clock(started),
        "monotonic_end": _clock(ended),
        "duration_seconds": round(max(0.0, ended - started), 6),
        "clock_domain": clock_domain,
        "wall_ts": _now(),
    }
    if extra:
        for key, value in extra.items():
            if key not in {"prompt", "content", "output", "params", "error_message", "command"}:
                record[key] = value
    with path.open("a", encoding="utf-8") as file:
        file.write(json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n")
        file.flush()


# 将 worker 内的诊断文件复制到可长期保存的 artifact 目录
def copy_diagnostics(source: Path, destination: Path) -> bool:
    if not source.is_file():
        return False
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, destination)
    return True


# 从 worker 异常的类型和兼容旧错误文本提取明确的外部执行事实
def execution_fact_from_error(error: object) -> dict[str, str]:
    outcome = getattr(error, "execution_outcome", None)
    root_cause = getattr(error, "root_cause", None)
    score_status = getattr(error, "score_status", None)
    if isinstance(outcome, str) and isinstance(root_cause, str):
        return {
            "execution_outcome": outcome,
            "root_cause": root_cause,
            "score_status": score_status if isinstance(score_status, str) else "NOT_SCORED",
        }
    text = str(error)
    if text.startswith("eval worker timeout after "):
        return {
            "execution_outcome": "TRIAL_WALL_TIMEOUT",
            "root_cause": "UNKNOWN",
            "score_status": "NOT_SCORED",
        }
    if text.startswith("eval worker failed rc="):
        return {
            "execution_outcome": "WORKER_ERROR",
            "root_cause": "WORKER",
            "score_status": "NOT_SCORED",
        }
    return {
        "execution_outcome": "HARNESS_ERROR",
        "root_cause": "HARNESS",
        "score_status": "NOT_SCORED",
    }


# 根据 Agent 状态和安全阶段事实推导执行结论，不把未知原因猜成环境失败
def infer_execution_fact(
    *,
    agent_status: str,
    agent_reason: str | None,
    diagnostics: dict[str, Any] | None = None,
    external_error: object | None = None,
    score_status: str = "NOT_SCORED",
) -> dict[str, str]:
    if external_error is not None:
        return execution_fact_from_error(external_error)
    diagnostics = diagnostics or {}
    evaluation_limit = diagnostics.get("evaluation_limit")
    if isinstance(evaluation_limit, dict):
        outcome = evaluation_limit.get("outcome")
        if outcome in {
            "MODEL_CALL_LIMIT",
            "TOKEN_LIMIT",
            "TOKEN_USAGE_UNAVAILABLE",
        }:
            return {
                "execution_outcome": str(outcome),
                "root_cause": "EVALUATION",
                "score_status": "NOT_SCORED",
            }
    provider_outcomes = diagnostics.get("provider_outcomes", [])
    if not isinstance(provider_outcomes, list):
        provider_outcomes = []
    if agent_reason == "exceeded_max_steps" or agent_reason == "max_steps_incomplete":
        outcome = "TASK_LIMIT"
        root = "AGENT"
    elif agent_reason == "llm_error":
        if "PROVIDER_STREAM_IDLE_TIMEOUT" in provider_outcomes:
            outcome = "PROVIDER_STREAM_IDLE_TIMEOUT"
        elif "PROVIDER_ATTEMPT_TIMEOUT" in provider_outcomes:
            outcome = "PROVIDER_ATTEMPT_TIMEOUT"
        else:
            outcome = "PROVIDER_ERROR"
        root = "PROVIDER"
    elif agent_status == "success":
        outcome = "COMPLETED"
        root = "NONE"
    elif agent_reason == "runtime_error":
        outcome = "AGENT_ERROR"
        root = "AGENT"
    elif agent_status == "failed":
        outcome = "UNKNOWN"
        root = "UNKNOWN"
    else:
        outcome = "UNKNOWN"
        root = "UNKNOWN"
    return {
        "execution_outcome": outcome,
        "root_cause": root,
        "score_status": score_status,
    }


# 从 Agent 工作区外归档异常执行证据，并兼容旧调用方的 workspace 内诊断路径
def archive_workspace_diagnostics(
    workspace: Path,
    artifact_dir: Path,
    error: object,
    *,
    control_dir: Path | None = None,
    session_root: Path | None = None,
) -> dict[str, str]:
    fact = execution_fact_from_error(error)
    artifact_dir.mkdir(parents=True, exist_ok=True)
    # 新 worker 把诊断与 SessionStore 放进 control_dir；None 仅保留历史 adapter 兼容性。
    control_root = control_dir or workspace
    effective_session_root = session_root or (
        control_root / "sessions" if control_dir is not None else workspace / ".eval_sessions"
    )
    source = control_root / ".eval_execution_diagnostics.jsonl"
    destination = artifact_dir / "execution_diagnostics.jsonl"
    diagnostics_copied = copy_diagnostics(source, destination)
    if not diagnostics_copied:
        safe_events: list[dict[str, Any]] = []
        for path in sorted(effective_session_root.glob("*/runs/*/events.jsonl")):
            try:
                lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
            except OSError:
                continue
            for line in lines:
                try:
                    raw = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if isinstance(raw, dict):
                    safe_events.append(safe_event_record(raw))
        with destination.open("w", encoding="utf-8") as file:
            for event in safe_events:
                file.write(json.dumps(event, ensure_ascii=False, sort_keys=True) + "\n")
                file.flush()
    # partial_events 保留旧消费者入口，但内容改为同一份脱敏诊断证据。
    shutil.copy2(destination, artifact_dir / "partial_events.jsonl")
    summary = summarize_diagnostics(destination)
    token_usage = dict(summary["token_usage"])
    token_usage["schema_version"] = DIAGNOSTICS_SCHEMA_VERSION
    token_usage["total_tokens_including_cache"] = sum(
        token_usage[key] for key in _TOKEN_USAGE_FIELD_MAP
    )
    if not diagnostics_copied:
        # 原始事件回退投影无法判断超时瞬间是否仍有请求在途。
        token_usage["pending_provider_response"] = None
    # 用量完整性描述账目是否闭合，与是否拿到能力评分是两件事。
    token_usage["token_usage_complete"] = bool(token_usage["token_usage_complete"])
    token_usage["score_status"] = fact["score_status"]
    (artifact_dir / "token_usage.json").write_text(
        json.dumps(token_usage, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    worker_marker = read_worker_exit_marker(control_root)
    lifecycle = worker_marker.get("lifecycle")
    if not isinstance(lifecycle, dict):
        lifecycle = collect_worker_lifecycle(workspace, session_root=effective_session_root)
    exit_info = {
        "schema_version": DIAGNOSTICS_SCHEMA_VERSION,
        "exit_reason": worker_marker.get("exit_reason", fact["execution_outcome"]),
        "cause_classification": fact["execution_outcome"].lower(),
        "execution_outcome": fact["execution_outcome"],
        "root_cause": fact["root_cause"],
        "score_status": fact["score_status"],
        "event_count": summary["record_count"],
        "last_activity": summary["last_activity"],
        "active_phases": summary["active_phases"],
        "token_usage": token_usage,
        "run_finished_seen": lifecycle.get("run_finished_seen", False),
        "run_finished": lifecycle.get("run_finished", []),
        "checkpoints": lifecycle.get("checkpoints", []),
        "worker_exception_type": worker_marker.get("worker_exception_type"),
        "worker_exception_message": worker_marker.get("worker_exception_message"),
        "stderr_tail": worker_marker.get("stderr_tail"),
        "worker_result_exists": worker_marker.get("worker_result_exists"),
        "evaluator_result_read": worker_marker.get("evaluator_result_read"),
        "worker_process": worker_marker,
    }
    (artifact_dir / "worker_exit.json").write_text(
        json.dumps(exit_info, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return fact


class ExecutionDiagnostics:
    """在外部 control_dir 追加安全阶段、心跳和最后活动证据。"""

    # 初始化诊断器；path 位于 Agent workspace 外，截止后由父进程复制到 artifact
    def __init__(
        self,
        path: Path,
        *,
        heartbeat_interval_seconds: float = DEFAULT_HEARTBEAT_INTERVAL_SECONDS,
    ) -> None:
        self.path = path
        self._heartbeat_interval = max(0.1, heartbeat_interval_seconds)
        self._file: Any = None
        self._heartbeat_task: asyncio.Task[None] | None = None
        self._started = 0.0
        self._active: dict[str, dict[str, Any]] = {}
        self._last_activity: dict[str, Any] | None = None
        self._phase_last_activity: dict[str, float] = {}
        self._provider_ids: dict[tuple[str, int], str] = {}
        self._tool_ids: dict[str, str] = {}
        self._counter = 0

    # 创建诊断文件并启动周期心跳
    async def start(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._file = self.path.open("a", encoding="utf-8")
        self._started = time.monotonic()
        self._append(
            {
                "schema_version": DIAGNOSTICS_SCHEMA_VERSION,
                "record_type": "execution.started",
                "phase": "worker",
                "phase_id": "worker",
                "outcome": "IN_FLIGHT",
                "monotonic_start": _clock(self._started),
                "monotonic_end": _clock(self._started),
                "duration_seconds": 0.0,
                "clock_domain": "worker",
                "wall_ts": _now(),
            }
        )
        self._heartbeat_task = asyncio.create_task(self._heartbeat_loop())

    # 将诊断器注册为 EventBus 观察者，不参与 Agent 决策
    def subscribe(self, bus: EventBus) -> None:
        bus.subscribe(self.handle)

    # 观察一条原始事件并更新安全阶段状态
    async def handle(self, event: BaseModel) -> None:
        try:
            self._handle_event(event)
        except Exception:
            # 诊断失败不能改变 Agent 的执行和评分语义。
            return

    # 在 provider 调用前创建或复用 provider 阶段
    def start_provider(self, run_id: str, step: int) -> str:
        key = (run_id, step)
        phase_id = self._provider_ids.get(key)
        if phase_id is None:
            phase_id = f"provider:{run_id}:{step}"
            self._provider_ids[key] = phase_id
        if phase_id not in self._active:
            self._start_phase(phase_id, "provider", run_id=run_id, step=step)
        self._touch(phase_id, event="provider.call_started")
        return phase_id

    # 在 provider 返回、失败或被截止后关闭 provider 阶段
    def finish_provider(self, phase_id: str, outcome: str) -> None:
        self._finish_phase(phase_id, outcome)

    # 记录评测控制器的安全额度终态，避免额度中断被误读为 Provider 故障。
    def record_evaluation_limit(
        self,
        outcome: str,
        *,
        completed_model_responses: int,
        cumulative_tokens_including_cache: int,
    ) -> None:
        self._append(
            {
                "schema_version": DIAGNOSTICS_SCHEMA_VERSION,
                "record_type": "evaluation.limit",
                "phase": "evaluation_budget",
                "outcome": outcome,
                "completed_model_responses": completed_model_responses,
                "cumulative_tokens_including_cache": cumulative_tokens_including_cache,
                "clock_domain": "worker",
                "wall_ts": _now(),
            }
        )

    # 每次真实 Provider 请求只落提示哈希和预登记提示片段是否出现，不保存提示正文。
    def record_prompt_evidence(
        self,
        *,
        experiment_id: str,
        arm: str,
        run_id: str,
        step: int,
        request_index: int,
        system_prompt: str | None,
        registered_prompt_sha256: str,
        appendix_sha256: str,
        registered_prompt: str,
        appendix_text: str | None,
    ) -> None:
        actual_hash = (
            hashlib.sha256(system_prompt.encode("utf-8")).hexdigest()
            if isinstance(system_prompt, str)
            else None
        )
        appendix_occurrences = (
            system_prompt.count(appendix_text)
            if isinstance(system_prompt, str) and appendix_text
            else 0
        )
        self._append(
            {
                "schema_version": DIAGNOSTICS_SCHEMA_VERSION,
                "record_type": "prompt_evidence",
                "experiment_id": experiment_id,
                "arm": arm,
                "run_id": run_id,
                "step": step,
                "request_index": request_index,
                "system_prompt_sha256": actual_hash,
                "pre_registered_prompt_sha256": registered_prompt_sha256,
                "registered_prompt_present": bool(
                    registered_prompt
                    and isinstance(system_prompt, str)
                    and registered_prompt in system_prompt
                ),
                "pre_registered_appendix_sha256": appendix_sha256,
                "appendix_present": appendix_occurrences > 0,
                "appendix_occurrence_count": appendix_occurrences,
                "clock_domain": "worker",
                "wall_ts": _now(),
            }
        )

    # 返回 provider 阶段最近一次可观测活动的单调时间
    def provider_last_activity(self, phase_id: str) -> float:
        phase = self._active.get(phase_id)
        if phase is None:
            return time.monotonic()
        return self._phase_last_activity.get(phase_id, float(phase["monotonic_start"]))

    # 关闭诊断器并写入 worker 终态；未闭合阶段保持 UNKNOWN，避免猜测根因
    async def stop(
        self,
        *,
        outcome: str = "UNKNOWN",
        root_cause: str = "UNKNOWN",
        score_status: str = "NOT_SCORED",
    ) -> None:
        if self._heartbeat_task is not None:
            self._heartbeat_task.cancel()
            try:
                await self._heartbeat_task
            except asyncio.CancelledError:
                pass
            self._heartbeat_task = None
        ended = time.monotonic()
        for phase_id in list(self._active):
            self._finish_phase(phase_id, "UNKNOWN")
        self._append(
            {
                "schema_version": DIAGNOSTICS_SCHEMA_VERSION,
                "record_type": "execution.finished",
                "phase": "worker",
                "phase_id": "worker",
                "outcome": outcome,
                "root_cause": root_cause,
                "score_status": score_status,
                "monotonic_start": _clock(self._started),
                "monotonic_end": _clock(ended),
                "duration_seconds": round(max(0.0, ended - self._started), 6),
                "clock_domain": "worker",
                "wall_ts": _now(),
            }
        )
        if self._file is not None:
            self._file.flush()
            try:
                os.fsync(self._file.fileno())
            except OSError:
                pass
            self._file.close()
            self._file = None

    # 周期性写入活动阶段快照，覆盖 provider 无事件等待的停滞窗口
    async def _heartbeat_loop(self) -> None:
        while True:
            await asyncio.sleep(self._heartbeat_interval)
            now = time.monotonic()
            for phase_id, phase in list(self._active.items()):
                self._append(
                    {
                        "schema_version": DIAGNOSTICS_SCHEMA_VERSION,
                        "record_type": "heartbeat",
                        "phase": phase["phase"],
                        "phase_id": phase_id,
                        "outcome": "IN_FLIGHT",
                        "monotonic_start": _clock(float(phase["monotonic_start"])),
                        "monotonic_end": _clock(now),
                        "duration_seconds": round(
                            max(0.0, now - float(phase["monotonic_start"])), 6
                        ),
                        "clock_domain": "worker",
                        "last_activity": self._last_activity,
                        "wall_ts": _now(),
                    }
                )

    # 处理 Agent 事件并维护 provider、step、tool 的安全阶段
    def _handle_event(self, event: BaseModel) -> None:
        event_type = str(getattr(event, "type", type(event).__name__))
        run_id = getattr(event, "run_id", None)
        run_id = run_id if isinstance(run_id, str) else None
        step_value = getattr(event, "step", None)
        step = step_value if isinstance(step_value, int) else None
        phase = _event_phase(event_type)
        safe: dict[str, Any] = {
            "schema_version": DIAGNOSTICS_SCHEMA_VERSION,
            "record_type": "activity",
            "phase": phase,
            "event": event_type,
            "outcome": "OBSERVED",
            "monotonic_start": _clock(time.monotonic()),
            "monotonic_end": _clock(time.monotonic()),
            "duration_seconds": 0.0,
            "clock_domain": "worker",
            "wall_ts": getattr(event, "ts", None)
            if isinstance(getattr(event, "ts", None), str)
            else _now(),
        }
        if run_id is not None:
            safe["run_id"] = run_id
        if step is not None:
            safe["step"] = step

        if event_type == "run.started" and run_id is not None:
            self._start_phase(f"agent:{run_id}", "agent", run_id=run_id)
        elif event_type == "step.started" and run_id is not None and step is not None:
            self._start_phase(f"step:{run_id}:{step}", "agent_step", run_id=run_id, step=step)
            self.start_provider(run_id, step)
        elif event_type == "llm.token" and run_id is not None:
            self._touch_provider_for_run(run_id, event="llm.token")
        elif event_type == "llm.usage" and run_id is not None:
            self._touch_provider_for_run(run_id, event="llm.usage")
            safe.update(
                _safe_token_usage(
                    {
                        source_key: getattr(event, source_key, None)
                        for source_key in _TOKEN_USAGE_FIELD_MAP.values()
                    }
                )
            )
            for phase_id, phase_info in list(self._active.items()):
                if phase_info.get("phase") == "provider" and phase_info.get("run_id") == run_id:
                    self._finish_phase(phase_id, "SUCCESS")
        elif event_type == "tool.call_started" and run_id is not None:
            tool_name = getattr(event, "tool_name", None)
            tool_name = tool_name if isinstance(tool_name, str) else "unknown"
            raw_id = getattr(event, "tool_use_id", None)
            raw_id = raw_id if isinstance(raw_id, str) else f"tool-{self._counter}"
            phase_id = f"tool:{run_id}:{self._counter}"
            self._counter += 1
            self._tool_ids[raw_id] = phase_id
            self._start_phase(
                phase_id,
                "tool",
                run_id=run_id,
                step=step,
                tool_name=tool_name,
                extra={
                    "tool_name": tool_name,
                    **(
                        safe_command_metadata(getattr(event, "params", None))
                        if tool_name == "bash"
                        else {}
                    ),
                },
            )
            safe["tool_name"] = tool_name
            safe.update(
                safe_command_metadata(getattr(event, "params", None)) if tool_name == "bash" else {}
            )
        elif event_type in {"tool.call_finished", "tool.call_failed"}:
            raw_tool_id = getattr(event, "tool_use_id", None)
            tool_phase_id = (
                self._tool_ids.get(raw_tool_id) if isinstance(raw_tool_id, str) else None
            )
            if tool_phase_id is not None:
                outcome = "SUCCESS" if event_type == "tool.call_finished" else "ERROR"
                error_class = getattr(event, "error_class", None)
                if error_class == "timeout":
                    outcome = "TOOL_TIMEOUT"
                self._finish_phase(tool_phase_id, outcome)
            tool_name = getattr(event, "tool_name", None)
            if isinstance(tool_name, str):
                safe["tool_name"] = tool_name
            error_class = getattr(event, "error_class", None)
            if isinstance(error_class, str):
                safe["error_class"] = error_class
            exit_code = getattr(event, "exit_code", None)
            if isinstance(exit_code, int):
                safe["exit_code"] = exit_code
        elif event_type == "step.finished" and run_id is not None and step is not None:
            self._finish_phase(f"step:{run_id}:{step}", "SUCCESS")
        elif event_type == "run.finished" and run_id is not None:
            status = getattr(event, "status", None)
            reason = getattr(event, "reason", None)
            outcome = "SUCCESS" if status == "success" else "UNKNOWN"
            if reason in {"exceeded_max_steps", "max_steps_incomplete"}:
                outcome = "TASK_LIMIT"
            self._finish_phase(f"agent:{run_id}", outcome)
            for phase_id, phase_info in list(self._active.items()):
                if phase_info.get("run_id") == run_id and phase_info.get("phase") in {
                    "provider",
                    "agent_step",
                    "tool",
                }:
                    self._finish_phase(phase_id, "UNKNOWN")

        self._last_activity = {
            "event": event_type,
            "phase": phase,
            "monotonic": _clock(time.monotonic()),
            **({"run_id": run_id} if run_id is not None else {}),
            **({"step": step} if step is not None else {}),
            **({"tool_name": safe["tool_name"]} if "tool_name" in safe else {}),
        }
        safe["last_activity"] = self._last_activity
        self._append(safe)

    # 为阶段建立开始记录并记录其安全上下文
    def _start_phase(
        self,
        phase_id: str,
        phase: str,
        *,
        run_id: str | None = None,
        step: int | None = None,
        tool_name: str | None = None,
        extra: dict[str, Any] | None = None,
    ) -> None:
        if phase_id in self._active:
            return
        started = time.monotonic()
        data: dict[str, Any] = {
            "schema_version": DIAGNOSTICS_SCHEMA_VERSION,
            "record_type": "phase.started",
            "phase": phase,
            "phase_id": phase_id,
            "outcome": "IN_FLIGHT",
            "monotonic_start": _clock(started),
            "monotonic_end": _clock(started),
            "duration_seconds": 0.0,
            "clock_domain": "worker",
            "wall_ts": _now(),
        }
        if run_id is not None:
            data["run_id"] = run_id
        if step is not None:
            data["step"] = step
        if tool_name is not None:
            data["tool_name"] = tool_name
        if extra:
            data.update(
                {
                    key: value
                    for key, value in extra.items()
                    if key
                    not in {"prompt", "content", "output", "params", "error_message", "command"}
                }
            )
        self._active[phase_id] = {
            "phase": phase,
            "monotonic_start": started,
            "run_id": run_id,
            "step": step,
            "tool_name": tool_name,
            **(extra or {}),
        }
        self._phase_last_activity[phase_id] = started
        self._append(data)

    # 为阶段写入结束记录并从活动集合移除
    def _finish_phase(self, phase_id: str, outcome: str) -> None:
        phase = self._active.pop(phase_id, None)
        if phase is None:
            return
        ended = time.monotonic()
        started = float(phase["monotonic_start"])
        data: dict[str, Any] = {
            "schema_version": DIAGNOSTICS_SCHEMA_VERSION,
            "record_type": "phase.finished",
            "phase": phase["phase"],
            "phase_id": phase_id,
            "outcome": outcome,
            "monotonic_start": _clock(started),
            "monotonic_end": _clock(ended),
            "duration_seconds": round(max(0.0, ended - started), 6),
            "clock_domain": "worker",
            "wall_ts": _now(),
        }
        for key in ("run_id", "step", "tool_name", "command_category", "command_fingerprint"):
            if key in phase:
                data[key] = phase[key]
        self._append(data)
        self._phase_last_activity.pop(phase_id, None)

    # 更新指定阶段的最近活动时间并保存安全事件名
    def _touch(self, phase_id: str, *, event: str) -> None:
        if phase_id in self._active:
            self._phase_last_activity[phase_id] = time.monotonic()
        self._last_activity = {
            "event": event,
            "phase": self._active.get(phase_id, {}).get("phase", "unknown"),
            "monotonic": _clock(time.monotonic()),
        }

    # 更新同一 run 当前所有 provider 阶段的心跳
    def _touch_provider_for_run(self, run_id: str, *, event: str) -> None:
        for phase_id, phase in self._active.items():
            if phase.get("phase") == "provider" and phase.get("run_id") == run_id:
                self._touch(phase_id, event=event)

    # 追加一行诊断记录；诊断写盘故障不得改变执行结果
    def _append(self, record: dict[str, Any]) -> None:
        if self._file is None:
            return
        try:
            self._file.write(json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n")
            self._file.flush()
        except (OSError, TypeError, ValueError):
            return


from .diagnostic_provider import (  # noqa: E402
    DiagnosticProvider,
    EvaluationBudgetExceeded,
    ProviderAttemptTimeout,
    ProviderStreamIdleTimeout,
)

__all__ = [
    "DIAGNOSTICS_SCHEMA_VERSION",
    "DiagnosticProvider",
    "EvaluationBudgetExceeded",
    "ExecutionDiagnostics",
    "ProviderAttemptTimeout",
    "ProviderStreamIdleTimeout",
    "append_phase_record",
    "archive_workspace_diagnostics",
    "copy_diagnostics",
    "execution_fact_from_error",
    "infer_execution_fact",
    "load_diagnostic_records",
    "safe_command_metadata",
    "safe_diagnostic_text",
    "safe_stderr_tail",
    "safe_event_record",
    "collect_worker_lifecycle",
    "read_worker_exit_marker",
    "summarize_diagnostics",
]
