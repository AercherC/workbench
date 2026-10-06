"""执行事实、分层截止与安全诊断证据的回归测试。"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from evals.kama_eval.execution_diagnostics import (
    DiagnosticProvider,
    ExecutionDiagnostics,
    ProviderAttemptTimeout,
    ProviderStreamIdleTimeout,
    archive_workspace_diagnostics,
    collect_worker_lifecycle,
    execution_fact_from_error,
    infer_execution_fact,
    safe_event_record,
    summarize_diagnostics,
)
from kama_claude.core.bus.events import (
    LlmUsageEvent,
    RunFinishedEvent,
    RunStartedEvent,
    StepFinishedEvent,
    StepStartedEvent,
    ToolCallFailedEvent,
    ToolCallStartedEvent,
)
from kama_claude.core.events.bus import EventBus
from kama_claude.core.llm.types import LlmResponse


class _SlowProvider:
    """用于验证 provider 分层截止的最小异步 provider。"""

    async def chat(self, messages, tool_schemas, bus, run_id, *, step=0, system=None):
        await asyncio.sleep(0.05)
        return LlmResponse(stop_reason="end_turn")


# 功能：验证阶段事件、心跳与命令元数据只留下安全字段，并且所有阶段具备时钟事实。
# 设计：经 EventBus 发布包含伪敏感文本的真实事件，确认诊断 observer 只保存安全投影和阶段闭合结果。
async def test_diagnostics_redact_payload_and_close_phases(tmp_path: Path) -> None:
    path = tmp_path / "execution_diagnostics.jsonl"
    diagnostics = ExecutionDiagnostics(path, heartbeat_interval_seconds=0.1)
    bus = EventBus()
    await diagnostics.start()
    diagnostics.subscribe(bus)
    await bus.publish(RunStartedEvent(run_id="run-1", goal="prompt SECRET", ts="now"))
    await bus.publish(StepStartedEvent(run_id="run-1", step=1, ts="now"))
    await asyncio.sleep(0.11)
    await bus.publish(
        ToolCallStartedEvent(
            run_id="run-1",
            tool_use_id="tool-1",
            tool_name="bash",
            params={"command": "pytest --token SECRET", "api_key": "SECRET"},
            ts="now",
        )
    )
    await bus.publish(
        ToolCallFailedEvent(
            run_id="run-1",
            tool_use_id="tool-1",
            tool_name="bash",
            error_class="timeout",
            error_message="output SECRET",
            elapsed_ms=10,
            ts="now",
        )
    )
    await bus.publish(
        LlmUsageEvent(
            run_id="run-1",
            input_tokens=1,
            output_tokens=1,
            cache_read_input_tokens=0,
            cache_creation_input_tokens=0,
            ts="now",
        )
    )
    await bus.publish(StepFinishedEvent(run_id="run-1", step=1, ts="now"))
    await bus.publish(
        RunFinishedEvent(run_id="run-1", status="success", steps=1, ts="now")
    )
    await diagnostics.stop(outcome="COMPLETED", root_cause="NONE")

    raw = path.read_text(encoding="utf-8")
    assert "SECRET" not in raw
    records = [json.loads(line) for line in raw.splitlines()]
    assert {record.get("phase") for record in records} >= {
        "agent",
        "agent_step",
        "provider",
        "tool",
    }
    assert any(record.get("outcome") == "TOOL_TIMEOUT" for record in records)
    usage_record = next(record for record in records if record.get("event") == "llm.usage")
    assert usage_record["input_tokens"] == 1
    assert usage_record["output_tokens"] == 1
    assert usage_record["cache_read_tokens"] == 0
    assert usage_record["cache_creation_tokens"] == 0
    assert usage_record["token_usage_complete"] is True
    assert summarize_diagnostics(path)["token_usage"] == {
        "input_tokens": 1,
        "output_tokens": 1,
        "cache_read_tokens": 0,
        "cache_creation_tokens": 0,
        "provider_response_count": 1,
        "pending_provider_response": False,
        "token_usage_complete": True,
    }
    for record in records:
        if record.get("record_type") in {"phase.started", "phase.finished", "heartbeat"}:
            assert "monotonic_start" in record
            assert "monotonic_end" in record
            assert "duration_seconds" in record


# 验证 attempt 截止将未返回的 provider 调用归因到 provider，而不是墙钟或 Agent。
async def test_provider_attempt_timeout_is_observable(tmp_path: Path) -> None:
    path = tmp_path / "execution_diagnostics.jsonl"
    diagnostics = ExecutionDiagnostics(path)
    await diagnostics.start()
    provider = DiagnosticProvider(
        _SlowProvider(), diagnostics, attempt_timeout_seconds=0.01
    )
    with pytest.raises(ProviderAttemptTimeout):
        await provider.chat([], [], EventBus(), "run-1", step=1)
    await diagnostics.stop(outcome="PROVIDER_ATTEMPT_TIMEOUT", root_cause="PROVIDER")
    summary = summarize_diagnostics(path)
    assert "PROVIDER_ATTEMPT_TIMEOUT" in summary["provider_outcomes"]


# 验证 stream idle 截止可单独识别无新活动的 provider 停滞窗口。
async def test_provider_stream_idle_timeout_is_observable(tmp_path: Path) -> None:
    path = tmp_path / "execution_diagnostics.jsonl"
    diagnostics = ExecutionDiagnostics(path)
    await diagnostics.start()
    provider = DiagnosticProvider(
        _SlowProvider(), diagnostics, stream_idle_timeout_seconds=0.01
    )
    with pytest.raises(ProviderStreamIdleTimeout):
        await provider.chat([], [], EventBus(), "run-1", step=1)
    await diagnostics.stop(outcome="PROVIDER_STREAM_IDLE_TIMEOUT", root_cause="PROVIDER")
    summary = summarize_diagnostics(path)
    assert "PROVIDER_STREAM_IDLE_TIMEOUT" in summary["provider_outcomes"]


# 验证 task limit、provider error、tool timeout 和 worker 异常不会互相污染根因分类。
def test_execution_fact_classification_is_conservative() -> None:
    assert infer_execution_fact(
        agent_status="failed", agent_reason="exceeded_max_steps"
    ) == {
        "execution_outcome": "TASK_LIMIT",
        "root_cause": "AGENT",
        "score_status": "NOT_SCORED",
    }
    assert infer_execution_fact(
        agent_status="failed",
        agent_reason="llm_error",
        diagnostics={"provider_outcomes": []},
    )["execution_outcome"] == "PROVIDER_ERROR"
    assert infer_execution_fact(
        agent_status="success",
        agent_reason=None,
        diagnostics={"tool_outcomes": ["TOOL_TIMEOUT"]},
    )["execution_outcome"] == "COMPLETED"
    assert execution_fact_from_error(
        RuntimeError("eval worker timeout after 120s case=HC01")
    )["execution_outcome"] == "TRIAL_WALL_TIMEOUT"
    assert execution_fact_from_error(
        RuntimeError("eval worker failed rc=1 case=HC01")
    )["root_cause"] == "WORKER"
    assert execution_fact_from_error(
        RuntimeError("unexpected harness failure")
    )["root_cause"] == "HARNESS"


# 功能：验证 run.finished 只保留终态字段并清理敏感文本。
# 设计：直接使用原始事件测试安全投影，避免依赖真实 Agent 运行时。
def test_safe_event_record_preserves_terminal_facts_without_secrets() -> None:
    record = safe_event_record(
        {
            "type": "run.finished",
            "run_id": "run-1",
            "status": "failed",
            "reason": "api_key=secret-value",
            "steps": 7,
        }
    )
    assert record["status"] == "failed"
    assert record["steps"] == 7
    assert "secret-value" not in json.dumps(record)
    assert "redacted" in str(record["reason"])


# 功能：验证超时回放投影保留已完成用量数字并丢弃正文、参数和密钥。
# 设计：对带敏感字段的原始 usage event 调用同一安全投影，确保只允许四类整数进入诊断产物。
def test_safe_event_record_preserves_numeric_usage_only() -> None:
    record = safe_event_record(
        {
            "type": "llm.usage",
            "input_tokens": 12,
            "output_tokens": 5,
            "cache_read_input_tokens": 8,
            "cache_creation_input_tokens": 2,
            "prompt": "private prompt",
            "response": "private response",
            "params": {"command": "private command"},
            "api_key": "secret-key-value",
        }
    )

    assert record["input_tokens"] == 12
    assert record["output_tokens"] == 5
    assert record["cache_read_tokens"] == 8
    assert record["cache_creation_tokens"] == 2
    assert record["token_usage_complete"] is True
    assert "private" not in json.dumps(record)
    assert "secret-key-value" not in json.dumps(record)


# 功能：验证 worker 可从持久化事件与 checkpoint 提取终态证据。
# 设计：模拟真实 workspace 目录结构，并确认目标文本不进入生命周期产物。
def test_collect_worker_lifecycle_extracts_terminal_evidence(tmp_path: Path) -> None:
    run_dir = tmp_path / ".eval_sessions" / "sess-1" / "runs" / "run-1"
    run_dir.mkdir(parents=True)
    (run_dir / "events.jsonl").write_text(
        json.dumps(
            {
                "type": "run.finished",
                "run_id": "run-1",
                "status": "failed",
                "reason": "authorization=secret-value",
                "steps": 3,
            }
        )
        + "\n",
        encoding="utf-8",
    )
    (run_dir / "run_state.json").write_text(
        json.dumps(
            {
                "run_id": "run-1",
                "status": "failed",
                "reason": "terminal reason",
                "phase": "agent",
                "step": 3,
                "terminal_finalized": True,
                "goal": "secret prompt",
            }
        ),
        encoding="utf-8",
    )
    lifecycle = collect_worker_lifecycle(tmp_path)
    assert lifecycle["run_finished_seen"] is True
    assert lifecycle["run_finished"][0]["status"] == "failed"
    assert lifecycle["checkpoints"][0]["terminal_finalized"] is True
    assert "secret-value" not in json.dumps(lifecycle)
    assert "secret prompt" not in json.dumps(lifecycle)


# 功能：验证 worker marker 会被归档到统一的可复核退出证据。
# 设计：同时覆盖异常、stderr、run.finished、checkpoint 与 evaluator read 状态。
def test_archive_workspace_diagnostics_includes_worker_exit_evidence(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    control_dir = tmp_path / "control"
    run_dir = control_dir / "sessions" / "sess-1" / "runs" / "run-1"
    run_dir.mkdir(parents=True)
    (run_dir / "events.jsonl").write_text(
        json.dumps(
            {"type": "run.finished", "run_id": "run-1", "status": "failed", "steps": 2}
        )
        + "\n",
        encoding="utf-8",
    )
    (run_dir / "run_state.json").write_text(
        json.dumps({"status": "failed", "terminal_finalized": True}), encoding="utf-8"
    )
    (control_dir / ".eval_worker_exit.json").write_text(
        json.dumps(
            {
                "exit_reason": "worker_exception",
                "worker_exception_type": "RuntimeError",
                "worker_exception_message": "safe message",
                "stderr_tail": "Traceback ...",
                "returncode": 1,
                "worker_result_exists": False,
                "evaluator_result_read": False,
            }
        ),
        encoding="utf-8",
    )
    artifact = tmp_path / "artifact"
    archive_workspace_diagnostics(
        workspace,
        artifact,
        RuntimeError("eval worker failed rc=1 case=HC01"),
        control_dir=control_dir,
        session_root=control_dir / "sessions",
    )
    assert not (workspace / ".eval_worker_exit.json").exists()
    payload = json.loads((artifact / "worker_exit.json").read_text(encoding="utf-8"))
    assert payload["run_finished_seen"] is True
    assert payload["worker_exception_type"] == "RuntimeError"
    assert payload["worker_result_exists"] is False
    assert payload["evaluator_result_read"] is False
    assert payload["worker_process"]["returncode"] == 1

# 功能：验证旧诊断模块继续导出拆分后的同一组 Provider 公共对象。
# 设计：比较两个模块导出对象的身份，直接覆盖兼容导入路径约束。
def test_diagnostic_provider_legacy_exports_keep_identity() -> None:
    from evals.kama_eval import diagnostic_provider, execution_diagnostics

    for name in (
        "DiagnosticProvider",
        "ProviderAttemptTimeout",
        "ProviderStreamIdleTimeout",
        "EvaluationBudgetExceeded",
    ):
        assert getattr(execution_diagnostics, name) is getattr(diagnostic_provider, name)

