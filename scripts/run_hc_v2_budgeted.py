"""按冻结身份、trial 数和累计 token 额度控制 HC-v2-test 真实评测批次。"""

# ruff: noqa: E402  # 直运行入口需先固定仓库导入根再加载仓库模块

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import subprocess
import sys
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[1]
# 支持从任意当前目录直接运行脚本时导入仓库内评测模块。
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from evals.coding_capability_v1.loader import (
    case_hash,
    discover_hc_v2_test_cases,
)
from evals.coding_capability_v1.provenance import (
    evaluation_protocol_hash,
    runtime_baseline_hash,
)
from evals.kama_eval.execution_diagnostics import load_diagnostic_records

FREEZE_PATH = PROJECT_ROOT / "evals/coding_capability_v1/hc_v2_test_protocol_v2_freeze_manifest.json"
DEFAULT_MAX_TRIALS = 3
MAX_ALLOWED_TRIALS = 3
# HC-v2-dev 与旧 R6 用量留有约 50% 以上空间，并给每题保留独立 token 截止。
DEFAULT_MAX_TOKENS = 3_600_000
MAX_ALLOWED_TOKENS = 3_600_000
MAX_MODEL_RESPONSES_PER_TRIAL = 39
MAX_TOKENS_PER_TRIAL = 1_200_000
DEFAULT_PILOT_CASES = ("HC01", "HC06", "HC10")


@dataclass(frozen=True)
class TrialUsage:
    """记录单次 trial 的新输入、输出及缓存 token，缓存项单独保留。"""

    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_creation_tokens: int = 0
    llm_usage_events: int = 0
    token_usage_complete: bool = True

    # 计算包含缓存读写的 token 总量，用于批次上限判断。
    @property
    def total_tokens(self) -> int:
        return (
            self.input_tokens
            + self.output_tokens
            + self.cache_read_tokens
            + self.cache_creation_tokens
        )

    # 将分项用量汇总为可落盘的机器可读字典。
    def as_dict(self) -> dict[str, int | bool]:
        return {
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "cache_read_tokens": self.cache_read_tokens,
            "cache_creation_tokens": self.cache_creation_tokens,
            "provider_response_count": self.llm_usage_events,
            "total_tokens_including_cache": self.total_tokens,
            "token_usage_complete": self.token_usage_complete,
        }


class BatchBudget:
    """限制本批新启动 trial 数，并在每题结束后累计真实 usage。"""

    # 创建批次额度状态；正值约束避免意外退化成无限批次。
    def __init__(self, max_trials: int, max_tokens: int) -> None:
        if max_trials <= 0 or max_tokens <= 0:
            raise ValueError("max_trials and max_tokens must be positive")
        self.max_trials = max_trials
        self.max_tokens = max_tokens
        self.launched_trials = 0
        self.usage = TrialUsage()
        self.stop_reason: str | None = None

    # 判断是否仍可启动一题，并在额度耗尽时固定停止原因。
    def can_start_trial(self) -> bool:
        if self.stop_reason is not None:
            return False
        if self.launched_trials >= self.max_trials:
            self.stop_reason = "TRIAL_CAP_REACHED"
            return False
        if self.usage.total_tokens >= self.max_tokens:
            self.stop_reason = "TOKEN_CAP_REACHED"
            return False
        return True

    # 记录一次已启动的真实模型 trial。
    def mark_trial_started(self) -> None:
        if not self.can_start_trial():
            raise RuntimeError(self.stop_reason or "batch budget exhausted")
        self.launched_trials += 1

    # 累计已结束 trial 用量，并在未评分或达到 token 上限时停止后续题目。
    def record_trial(self, usage: TrialUsage, score_status: str) -> None:
        self.usage = TrialUsage(
            input_tokens=self.usage.input_tokens + usage.input_tokens,
            output_tokens=self.usage.output_tokens + usage.output_tokens,
            cache_read_tokens=self.usage.cache_read_tokens + usage.cache_read_tokens,
            cache_creation_tokens=(
                self.usage.cache_creation_tokens + usage.cache_creation_tokens
            ),
            llm_usage_events=self.usage.llm_usage_events + usage.llm_usage_events,
            token_usage_complete=(
                self.usage.token_usage_complete and usage.token_usage_complete
            ),
        )
        if score_status != "SCORED":
            self.stop_reason = "UNSCORED_TRIAL"
        elif self.usage.total_tokens >= self.max_tokens:
            # 单个模型 trial 无法中途按累计 token 中断，故此时保存结果并停止后续题目。
            self.stop_reason = "TOKEN_CAP_REACHED_AFTER_TRIAL"


# 原子写入批次报告，确保每题结束后立即保存可恢复状态。
def _write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temp.replace(path)


# 按 R5 冻结清单重算 runtime、protocol、case 与 suite identity。
def verify_frozen_identity(freeze_path: Path = FREEZE_PATH) -> dict[str, Any]:
    freeze = json.loads(freeze_path.read_text(encoding="utf-8"))
    if freeze.get("manifest") != "HC-v2-test" or freeze.get("formal_agent_run") != "NOT_STARTED":
        raise RuntimeError("canonical freeze does not permit a new formal HC-v2-test run")
    if freeze.get("protocol_version") != "HC-v2-test-protocol-v2":
        raise RuntimeError("protocol freeze version is not HC-v2-test-protocol-v2")
    policy = freeze.get("pilot_policy", {})
    if (
        policy.get("case_ids") != list(DEFAULT_PILOT_CASES)
        or policy.get("max_trial_launches") != MAX_ALLOWED_TRIALS
        or policy.get("max_model_responses_per_trial") != MAX_MODEL_RESPONSES_PER_TRIAL
        or policy.get("max_tokens_per_trial_including_cache") != MAX_TOKENS_PER_TRIAL
        or policy.get("max_batch_tokens_including_cache") != MAX_ALLOWED_TOKENS
        or policy.get("case_wall_timeouts_seconds")
        != {"HC01": 120, "HC06": 240, "HC10": 120}
    ):
        raise RuntimeError("frozen protocol v2 pilot limits or cases changed")
    runtime_digest = runtime_baseline_hash(PROJECT_ROOT)
    protocol_digest = evaluation_protocol_hash(PROJECT_ROOT)
    if runtime_digest != freeze.get("runtime_baseline_hash"):
        raise RuntimeError("runtime_baseline_hash differs from the R5 freeze")
    if protocol_digest != freeze.get("evaluation_protocol_hash"):
        raise RuntimeError("evaluation_protocol_hash differs from the R5 freeze")
    cases = discover_hc_v2_test_cases()
    frozen_cases = {item["case_id"]: item for item in freeze.get("cases", [])}
    current_cases = {loaded.case.case_id: loaded for loaded in cases}
    if set(frozen_cases) != set(current_cases):
        raise RuntimeError("HC-v2-test case set differs from the R5 freeze")
    suite_parts: list[tuple[str, str]] = []
    for case_id, loaded in current_cases.items():
        digest = case_hash(loaded)
        if digest != frozen_cases[case_id].get("case_hash"):
            raise RuntimeError(f"{case_id} case hash differs from the R5 freeze")
        suite_parts.append((case_id, digest))
    suite_digest = hashlib.sha256(
        "".join(f"{case_id}\0{digest}\n" for case_id, digest in sorted(suite_parts)).encode()
    ).hexdigest()
    if suite_digest != freeze.get("suite_hash"):
        raise RuntimeError("HC-v2-test suite hash differs from the R5 freeze")
    frozen_cases = {item["case_id"]: item for item in freeze.get("cases", [])}
    for case_id, timeout in {"HC01": 120, "HC06": 240, "HC10": 120}.items():
        if frozen_cases.get(case_id, {}).get("wall_timeout_seconds") != timeout:
            raise RuntimeError(f"frozen pilot wall timeout differs: {case_id}")
    source_code = freeze.get("source_code", {})
    source_hashes = source_code.get("sha256_files", {})
    for relative_path in (
        "scripts/phase7b_r5_preflight.py",
        "scripts/run_hc_v2_budgeted.py",
    ):
        expected_hash = source_hashes.get(relative_path)
        file_path = PROJECT_ROOT / relative_path
        if (
            not isinstance(expected_hash, str)
            or not file_path.is_file()
            or hashlib.sha256(file_path.read_bytes()).hexdigest() != expected_hash
        ):
            raise RuntimeError(f"frozen source hash differs: {relative_path}")
    environment = freeze.get("environment", {})
    if (
        environment.get("python_version") != platform.python_version()
        or environment.get("platform") != platform.platform()
        or environment.get("dependency_lock_sha256")
        != hashlib.sha256((PROJECT_ROOT / "uv.lock").read_bytes()).hexdigest()
    ):
        raise RuntimeError("frozen evaluation environment differs")
    from kama_claude.core.config import get_config

    if freeze.get("model", {}).get("default_model") != get_config().llm.default_model:
        raise RuntimeError("frozen model differs from the configured default model")
    return {
        "freeze": freeze,
        "cases": cases,
        "runtime_baseline_hash": runtime_digest,
        "evaluation_protocol_hash": protocol_digest,
        "suite_hash": suite_digest,
    }


# 严格读取非负整数 token 字段，缺失、负数和布尔值都保持未知。
def _usage_integer(value: Any) -> int | None:
    if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
        return value
    return None


# 汇总原始 run 事件或脱敏 partial event 中已完成响应的用量。
def _read_usage_events(
    event_paths: list[Path], *, event_key: str, score_complete: bool
) -> tuple[TrialUsage | None, bool]:
    totals = {
        "input": 0,
        "output": 0,
        "cache_read": 0,
        "cache_creation": 0,
        "llm_usage_events": 0,
    }
    complete = True
    damaged = False
    for event_path in event_paths:
        try:
            lines = event_path.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            damaged = True
            continue
        for line in lines:
            if not line.strip():
                continue
            try:
                event = json.loads(line)
            except json.JSONDecodeError:
                damaged = True
                continue
            if not isinstance(event, dict) or event.get(event_key) != "llm.usage":
                continue
            totals["llm_usage_events"] += 1
            fields = (
                (
                    ("input", "input_tokens"),
                    ("output", "output_tokens"),
                    ("cache_read", "cache_read_input_tokens"),
                    ("cache_creation", "cache_creation_input_tokens"),
                )
                if event_key == "type"
                else (
                    ("input", "input_tokens"),
                    ("output", "output_tokens"),
                    ("cache_read", "cache_read_tokens"),
                    ("cache_creation", "cache_creation_tokens"),
                )
            )
            for total_key, event_field in fields:
                value = _usage_integer(event.get(event_field))
                if value is None:
                    # 不完整的 Provider 响应不能被解释为该字段消耗为零。
                    complete = False
                else:
                    totals[total_key] += value
            if "token_usage_complete" in event and event["token_usage_complete"] is not True:
                complete = False
    if totals["llm_usage_events"]:
        return (
            TrialUsage(
                input_tokens=totals["input"],
                output_tokens=totals["output"],
                cache_read_tokens=totals["cache_read"],
                cache_creation_tokens=totals["cache_creation"],
                llm_usage_events=totals["llm_usage_events"],
                token_usage_complete=(score_complete and complete and not damaged),
            ),
            damaged,
        )
    return None, damaged


# 从 run 事件、超时归档或 result metrics 读取分项 token 用量。
def read_trial_usage(result_path: Path) -> TrialUsage:
    result = json.loads(result_path.read_text(encoding="utf-8"))
    trial_dir = result_path.parent
    execution_outcome = result.get("execution_outcome")
    score_complete = result.get("score_status") == "SCORED"
    boundary_complete = execution_outcome in {"MODEL_CALL_LIMIT", "TOKEN_LIMIT"}
    diagnostic_path = trial_dir / "execution_diagnostics.jsonl"
    expected_responses: int | None = None
    for record in load_diagnostic_records(diagnostic_path):
        if record.get("record_type") == "evaluation.limit":
            expected_responses = _usage_integer(record.get("completed_model_responses"))
    event_paths = sorted((trial_dir / "runs").glob("*/events.jsonl"))
    usage, damaged_run_events = _read_usage_events(
        event_paths,
        event_key="type",
        score_complete=score_complete or boundary_complete,
    )
    if usage is not None:
        response_count = max(usage.llm_usage_events, expected_responses or 0)
        usage = replace(
            usage,
            llm_usage_events=response_count,
            token_usage_complete=(
                usage.token_usage_complete
                and not damaged_run_events
                and (expected_responses is None or expected_responses == usage.llm_usage_events)
                and execution_outcome != "TOKEN_USAGE_UNAVAILABLE"
            ),
        )
        return usage

    # 超时归档汇总只包含已完成响应；等待中的 Provider 响应由 complete 标记为未知。
    token_usage_path = trial_dir / "token_usage.json"
    if token_usage_path.is_file():
        try:
            payload = json.loads(token_usage_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            payload = None
        if isinstance(payload, dict):
            values = {
                name: _usage_integer(payload.get(name))
                for name in (
                    "input_tokens",
                    "output_tokens",
                    "cache_read_tokens",
                    "cache_creation_tokens",
                    "provider_response_count",
                )
            }
            if all(value is not None for value in values.values()):
                return TrialUsage(
                    input_tokens=values["input_tokens"] or 0,
                    output_tokens=values["output_tokens"] or 0,
                    cache_read_tokens=values["cache_read_tokens"] or 0,
                    cache_creation_tokens=values["cache_creation_tokens"] or 0,
                    llm_usage_events=max(
                        values["provider_response_count"] or 0, expected_responses or 0
                    ),
                    token_usage_complete=(
                        (score_complete or boundary_complete)
                        and payload.get("token_usage_complete") is True
                        and not damaged_run_events
                        and (expected_responses is None or expected_responses == values["provider_response_count"])
                        and execution_outcome != "TOKEN_USAGE_UNAVAILABLE"
                    ),
                )

    partial_path = trial_dir / "partial_events.jsonl"
    partial_path_to_read = (
        diagnostic_path if diagnostic_path.is_file() else partial_path
    )
    partial_usage, damaged_partial = _read_usage_events(
        [partial_path_to_read] if partial_path_to_read.is_file() else [],
        event_key="event",
        score_complete=score_complete or boundary_complete,
    )
    if partial_usage is not None:
        response_count = max(partial_usage.llm_usage_events, expected_responses or 0)
        partial_usage = replace(
            partial_usage,
            llm_usage_events=response_count,
            token_usage_complete=(
                partial_usage.token_usage_complete
                and not damaged_partial
                and not damaged_run_events
                and (expected_responses is None or expected_responses == partial_usage.llm_usage_events)
                and execution_outcome != "TOKEN_USAGE_UNAVAILABLE"
            ),
        )
        return partial_usage

    metrics = result.get("metrics", {})
    if not isinstance(metrics, dict):
        metrics = {}
    metric_fields = {
        "input_tokens": _usage_integer(metrics.get("input_tokens")),
        "output_tokens": _usage_integer(metrics.get("output_tokens")),
        "cache_read_tokens": _usage_integer(metrics.get("cache_read_tokens")),
        "cache_creation_tokens": _usage_integer(metrics.get("cache_creation_tokens")),
    }
    return TrialUsage(
        input_tokens=metric_fields["input_tokens"] or 0,
        output_tokens=metric_fields["output_tokens"] or 0,
        cache_read_tokens=metric_fields["cache_read_tokens"] or 0,
        cache_creation_tokens=metric_fields["cache_creation_tokens"] or 0,
        llm_usage_events=expected_responses or 0,
        token_usage_complete=(
            (score_complete or boundary_complete)
            and all(value is not None for value in metric_fields.values())
            and not damaged_run_events
            and not damaged_partial
            and execution_outcome != "TOKEN_USAGE_UNAVAILABLE"
        ),
    )


# 找出 CLI 汇总中真实结果或被复用结果的来源路径。
def _result_source(output_dir: Path, case_id: str) -> tuple[Path | None, str | None]:
    sources_path = output_dir / "trial_sources.json"
    if sources_path.is_file():
        rows = json.loads(sources_path.read_text(encoding="utf-8"))
        for row in rows:
            if row.get("case_id") == case_id and row.get("trial_id") == "trial-1":
                return Path(row["result_path"]), row.get("origin")
    result_path = output_dir / case_id / "trial-1" / "result.json"
    return (result_path, "new") if result_path.is_file() else (None, None)


# 执行 CLI 的单题单 trial 调用，并把已有 scored trial 限定为只读复用。
def _run_cli_case(case_id: str, output_dir: Path, resume_from: Path | None) -> int:
    command = [
        sys.executable,
        "-m",
        "evals.coding_capability_v1.cli",
        "--suite",
        "hc-v2-test",
        "--case",
        case_id,
        "--output",
        str(output_dir),
        "--max-model-responses",
        str(MAX_MODEL_RESPONSES_PER_TRIAL),
        "--max-tokens-including-cache",
        str(MAX_TOKENS_PER_TRIAL),
    ]
    if resume_from is not None:
        command.extend(["--resume-from", str(resume_from)])
    completed = subprocess.run(command, cwd=PROJECT_ROOT, check=False)
    return completed.returncode


# 运行代表题 pilot，再按冻结顺序逐题扩展，并在每题后更新批次报告。
def run_budgeted_batch(
    *,
    output_dir: Path,
    max_trials: int = DEFAULT_MAX_TRIALS,
    max_tokens: int = DEFAULT_MAX_TOKENS,
    pilot_cases: tuple[str, ...] = DEFAULT_PILOT_CASES,
    resume_from: Path | None = None,
    command_runner: Any = _run_cli_case,
) -> dict[str, Any]:
    if not 1 <= max_trials <= MAX_ALLOWED_TRIALS:
        raise ValueError(f"max_trials must be between 1 and {MAX_ALLOWED_TRIALS}")
    if not 1 <= max_tokens <= MAX_ALLOWED_TOKENS:
        raise ValueError(f"max_tokens must be between 1 and {MAX_ALLOWED_TOKENS}")
    identity = verify_frozen_identity()
    cases = identity["cases"]
    case_ids = [loaded.case.case_id for loaded in cases]
    if len(pilot_cases) > 3 or len(set(pilot_cases)) != len(pilot_cases):
        raise ValueError("pilot_cases must contain at most three unique ids")
    if tuple(pilot_cases) != DEFAULT_PILOT_CASES:
        raise ValueError("protocol v2 pilot cases are fixed to HC01, HC06, and HC10")
    if any(case_id not in case_ids for case_id in pilot_cases):
        raise ValueError("pilot case is outside the frozen HC-v2-test suite")
    if not pilot_cases:
        raise ValueError("pilot_cases must contain at least one case")
    if max_trials > len(case_ids):
        raise ValueError("max_trials cannot exceed the one-trial-per-case suite size")
    if output_dir.exists() and any(output_dir.iterdir()):
        raise RuntimeError(f"output directory is not empty: {output_dir}")
    if resume_from is not None:
        source_report_path = resume_from / "budgeted_batch_manifest.json"
        if not source_report_path.is_file():
            raise RuntimeError("resume source is not a budget-controlled real R6 batch")
        source_report = json.loads(source_report_path.read_text(encoding="utf-8"))
        if (
            source_report.get("evaluation_mode") != "REAL_MODEL_FROZEN_CAPABILITY"
            or source_report.get("capability_score_eligible") is not True
            or source_report.get("runtime_baseline_hash") != identity["runtime_baseline_hash"]
            or source_report.get("evaluation_protocol_hash") != identity["evaluation_protocol_hash"]
            or source_report.get("suite_hash") != identity["suite_hash"]
        ):
            raise RuntimeError("resume source identity is not the current frozen real R6 batch")
    output_dir.mkdir(parents=True, exist_ok=True)
    budget = BatchBudget(max_trials=max_trials, max_tokens=max_tokens)
    remaining = [case_id for case_id in case_ids if case_id not in pilot_cases]
    ordered_cases = [*pilot_cases, *remaining]
    planned: list[dict[str, Any]] = []
    report: dict[str, Any] = {
        "schema_version": 1,
        "evaluation_mode": "REAL_MODEL_FROZEN_CAPABILITY",
        "capability_score_eligible": True,
        "run_id": output_dir.name,
        "started_at": datetime.now(UTC).isoformat(),
        "pilot_case_ids": list(pilot_cases),
        "protocol_version": identity["freeze"]["protocol_version"],
        "model": identity["freeze"]["model"],
        "tool_whitelist": identity["freeze"]["tool_whitelist"],
        "default_trial_cap": DEFAULT_MAX_TRIALS,
        "max_trial_launches": max_trials,
        "trial_cap_explicitly_expanded": max_trials > DEFAULT_MAX_TRIALS,
        "trial_cap_policy": (
            "Protocol v2 hard cap is three launches; a completed score does not expand the pilot."
        ),
        "max_tokens_including_cache": max_tokens,
        "token_basis": [
            "input_tokens",
            "output_tokens",
            "cache_read_tokens",
            "cache_creation_tokens",
        ],
        "single_trial_model_budget": {
            "max_model_responses": MAX_MODEL_RESPONSES_PER_TRIAL,
            "max_tokens_including_cache": MAX_TOKENS_PER_TRIAL,
            "check_boundary": "after each completed response, before the next model request",
            "in_flight_response_may_exceed_token_limit": True,
        },
        "token_cap_note": (
            "Batch tokens are checked after each trial; its one in-flight response may exceed "
            "the single-trial or remaining batch token limit, then the batch stops."
        ),
        "runtime_baseline_hash": identity["runtime_baseline_hash"],
        "evaluation_protocol_hash": identity["evaluation_protocol_hash"],
        "suite_hash": identity["suite_hash"],
        "trials": planned,
        "launched_trial_count": 0,
        "scored_trial_count": 0,
        "not_scored_trial_count": 0,
        "usage": TrialUsage().as_dict(),
        "stop_reason": None,
        "status": "RUNNING",
    }
    report_path = output_dir / "budgeted_batch_manifest.json"
    _write_json(report_path, report)
    pilot_completed = 0

    for case_id in ordered_cases:
        if not budget.can_start_trial():
            break
        if case_id not in case_ids or budget.launched_trials >= max_trials:
            break
        case_output = output_dir / case_id
        resume_case = (
            resume_from / case_id
            if resume_from is not None
            and (resume_from / case_id / "run_manifest.json").is_file()
            else None
        )
        prior_result = (
            resume_case / case_id / "trial-1" / "result.json"
            if resume_case is not None
            else None
        )
        prior_trial_manifest = (
            resume_case / case_id / "trial-1" / "trial_manifest.json"
            if resume_case is not None
            else None
        )
        if prior_trial_manifest is not None and prior_trial_manifest.is_file() and (
            prior_result is None or not prior_result.is_file()
        ):
            budget.stop_reason = "PRIOR_TRIAL_RESULT_MISSING_NOT_RETRIED"
            break
        if prior_result is not None and prior_result.is_file():
            previous = json.loads(prior_result.read_text(encoding="utf-8"))
            if previous.get("score_status", "SCORED") != "SCORED":
                budget.stop_reason = "PRIOR_UNSCORED_TRIAL_NOT_RETRIED"
                break
        returncode = command_runner(case_id, case_output, resume_case)
        result_path, origin = _result_source(case_output, case_id)
        trial_manifest = case_output / case_id / "trial-1" / "trial_manifest.json"
        is_new_launch = origin != "reused" and trial_manifest.is_file()
        if is_new_launch:
            budget.mark_trial_started()
        if result_path is None or not result_path.is_file():
            if trial_manifest.is_file():
                budget.stop_reason = "TRIAL_RESULT_MISSING"
            else:
                budget.stop_reason = "PREFLIGHT_OR_LAUNCH_FAILED"
            planned.append(
                {
                    "case_id": case_id,
                    "origin": origin or "unknown",
                    "cli_returncode": returncode,
                    "result_path": str(result_path) if result_path else None,
                    "trial_launched": is_new_launch,
                    "score_status": "NOT_SCORED",
                    "usage": TrialUsage().as_dict(),
                }
            )
            report["stop_reason"] = budget.stop_reason
            report["status"] = "STOPPED"
            _update_report(report, budget)
            _write_json(report_path, report)
            break

        result = json.loads(result_path.read_text(encoding="utf-8"))
        score_status = str(result.get("score_status", "NOT_SCORED"))
        usage = read_trial_usage(result_path)
        if is_new_launch:
            budget.record_trial(usage, score_status)
        planned.append(
            {
                "case_id": case_id,
                "origin": origin or "unknown",
                "trial_launched": is_new_launch,
                "cli_returncode": returncode,
                "classification": result.get("classification"),
                "score_status": score_status,
                "execution_outcome": result.get("execution_outcome"),
                "result_path": str(result_path.resolve()),
                "usage": usage.as_dict(),
            }
        )
        if score_status != "SCORED":
            report["stop_detail"] = {
                "case_id": case_id,
                "execution_outcome": result.get("execution_outcome"),
                "score_reason": result.get("score_reason"),
                "token_usage_complete": usage.token_usage_complete,
            }
        if (
            is_new_launch
            and not usage.token_usage_complete
            and budget.stop_reason is None
        ):
            budget.stop_reason = "TOKEN_USAGE_UNAVAILABLE"
        if is_new_launch and usage.total_tokens == 0 and budget.stop_reason is None:
            budget.stop_reason = "TOKEN_USAGE_UNAVAILABLE"
        if score_status == "SCORED":
            report["scored_trial_count"] += 1
        else:
            report["not_scored_trial_count"] += 1
        if case_id in pilot_cases:
            pilot_completed += 1
        if budget.stop_reason is None and returncode != 0:
            budget.stop_reason = f"CLI_EXIT_{returncode}"
        if budget.stop_reason is None and not is_new_launch and origin != "reused":
            budget.stop_reason = "TRIAL_LAUNCH_UNCONFIRMED"
        if budget.stop_reason is None and pilot_completed == len(pilot_cases):
            report["pilot_gate"] = "PASS_ALL_SCORED"
        _update_report(report, budget)
        if budget.stop_reason is not None:
            report["stop_reason"] = budget.stop_reason
            report["status"] = "STOPPED"
            _write_json(report_path, report)
            break
        _write_json(report_path, report)

    final_stop_reason = report["stop_reason"] or budget.stop_reason or (
        "ALL_CASES_COMPLETED" if len(planned) == len(case_ids) else "BATCH_CAP_REACHED"
    )
    report["status"] = "COMPLETE" if final_stop_reason == "ALL_CASES_COMPLETED" else "STOPPED"
    report["completed_at"] = datetime.now(UTC).isoformat()
    _update_report(report, budget)
    # 最终结果由外层批次生命周期决定，避免同步额度状态时清空 ALL_CASES_COMPLETED。
    report["stop_reason"] = final_stop_reason
    _write_json(report_path, report)
    return report


# 同步预算状态到报告，保留 input/output/cache 分项以便核对实际 API usage。
def _update_report(report: dict[str, Any], budget: BatchBudget) -> None:
    report["launched_trial_count"] = budget.launched_trials
    report["usage"] = budget.usage.as_dict()
    report["token_cap_overshoot"] = (
        max(0, budget.usage.total_tokens - budget.max_tokens)
        if budget.usage.token_usage_complete
        else None
    )
    report["token_cap_overshoot_status"] = (
        "KNOWN" if budget.usage.token_usage_complete else "UNKNOWN_INCOMPLETE_TOKEN_USAGE"
    )
    if not budget.usage.token_usage_complete:
        report["token_usage_note"] = (
            "At least one trial has incomplete numeric token usage; the batch token subtotal "
            "and cap overshoot are unknown."
        )
    report["stop_reason"] = budget.stop_reason


# 解析预算参数并在正式调用前拒绝测试 Provider 环境覆盖。
def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("eval_output/phase7b-r6-hc-v2-protocol-v2"),
    )
    parser.add_argument(
        "--max-trials",
        type=int,
        default=DEFAULT_MAX_TRIALS,
        help="协议 v2 本批最多新启动 3 个 pilot；可用更小值缩减，不能扩展",
    )
    parser.add_argument(
        "--max-tokens",
        type=int,
        default=DEFAULT_MAX_TOKENS,
        help="本批累计输入、输出、cache read/create token 上限",
    )
    parser.add_argument(
        "--resume-from",
        type=Path,
        help="从同冻结身份、由本 wrapper 生成的真实 R6 批次只读复用已评分结果",
    )
    args = parser.parse_args(argv)
    if os.environ.get("KAMA_TEST_LLM"):
        raise SystemExit("refusing formal evaluation while KAMA_TEST_LLM is set")
    report = run_budgeted_batch(
        output_dir=args.output.resolve(),
        max_trials=args.max_trials,
        max_tokens=args.max_tokens,
        pilot_cases=DEFAULT_PILOT_CASES,
        resume_from=args.resume_from.resolve() if args.resume_from else None,
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["status"] == "COMPLETE" else 2


if __name__ == "__main__":
    raise SystemExit(main())
