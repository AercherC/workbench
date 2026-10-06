"""Coding capability run manifest 的构造与续跑协议校验。"""

from __future__ import annotations

import os
import platform
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from evals.coding_capability_v1.loader import LoadedCapabilityCase, case_hash
from evals.coding_capability_v1.provenance import (
    evaluation_protocol_hash,
    runtime_baseline_hash,
)
from evals.kama_eval.execution_diagnostics import DIAGNOSTICS_SCHEMA_VERSION
from evals.kama_eval.git_meta import git_info
from kama_claude.core.config import get_config


# 构造 runtime、evaluator、case 身份及完整执行预算。
def build_run_manifest(
    cases: list[LoadedCapabilityCase],
    *,
    run_id: str,
    trial_counts: dict[str, int],
    timeout_policy: dict[str, float | None] | None = None,
    model_budget_policy: dict[str, int | None] | None = None,
) -> dict[str, Any]:
    """记录 runtime/evaluator/case 三层 identity 与完整执行预算。"""
    root = Path(__file__).resolve().parents[2]
    config = get_config()
    git = git_info(root)
    runtime_digest = runtime_baseline_hash(root)
    protocol_digest = evaluation_protocol_hash(root)
    budget = {
        "max_steps": {loaded.case.case_id: loaded.case.max_steps for loaded in cases},
        "wall_timeout_seconds": {loaded.case.case_id: loaded.case.timeout for loaded in cases},
        "max_model_responses": (model_budget_policy or {}).get("max_model_responses"),
        "max_tokens_including_cache": (model_budget_policy or {}).get("max_tokens_including_cache"),
    }
    return {
        "run_id": run_id,
        "generated_at": datetime.now(UTC).isoformat(),
        "git_commit": git["git_commit"],
        "git_dirty": git["git_dirty"],
        "os": platform.platform(),
        "python": platform.python_version(),
        "model": config.llm.default_model,
        "provider": os.environ.get("KAMA_LLM_PROVIDER", "anthropic").lower(),
        "runtime_baseline_hash": runtime_digest,
        "evaluation_protocol_hash": protocol_digest,
        "evaluation_protocol_hash_algorithm": "sha256(relative_path\\0file_bytes)",
        "evaluation_protocol_scope": (
            "evals/kama_eval and evals/coding_capability_v1 Python evaluator code; "
            "case, test, cache and output directories excluded"
        ),
        "permission_mode": "eval unattended; no PermissionManager",
        "single_agent": True,
        "tool_profile": "coding-no-subagent",
        "budget": budget,
        "diagnostics_schema": DIAGNOSTICS_SCHEMA_VERSION,
        "execution_diagnostics_schema": DIAGNOSTICS_SCHEMA_VERSION,
        "timeout_policy": timeout_policy
        or {
            "provider_attempt_timeout_seconds": None,
            "provider_stream_idle_timeout_seconds": None,
        },
        "model_budget_policy": model_budget_policy
        or {
            "max_model_responses": None,
            "max_tokens_including_cache": None,
        },
        "cases": [
            {
                "case_id": loaded.case.case_id,
                "version": loaded.case.version,
                "hash": case_hash(loaded),
                "max_steps": loaded.case.max_steps,
                "timeout": loaded.case.timeout,
                "provider_attempt_timeout_seconds": (loaded.case.provider_attempt_timeout_seconds),
                "provider_stream_idle_timeout_seconds": (
                    loaded.case.provider_stream_idle_timeout_seconds
                ),
                "max_model_responses": (model_budget_policy or {}).get("max_model_responses"),
                "max_tokens_including_cache": (model_budget_policy or {}).get(
                    "max_tokens_including_cache"
                ),
                "trial_count": trial_counts[loaded.case.case_id],
            }
            for loaded in cases
        ],
    }


# 按既有协议字段顺序拒绝与当前运行身份不兼容的续跑清单。
def validate_resume_manifest(source_manifest: dict[str, Any], manifest: dict[str, Any]) -> None:
    """保留原续跑顶层协议与逐 case 身份校验语义。"""
    prior_cases = {item["case_id"]: item for item in source_manifest["cases"]}
    # 只复用同 runtime/evaluator/case 协议且已完成评分的 trial。
    for key in (
        "python",
        "model",
        "provider",
        "runtime_baseline_hash",
        "evaluation_protocol_hash",
        "tool_profile",
        "budget",
        "diagnostics_schema",
        "execution_diagnostics_schema",
        "timeout_policy",
        "model_budget_policy",
    ):
        if source_manifest.get(key) != manifest.get(key):
            raise RuntimeError(f"resume protocol mismatch: {key}")
    for item in manifest["cases"]:
        previous = prior_cases.get(item["case_id"])
        if previous is None:
            raise RuntimeError(f"resume case missing: {item['case_id']}")
        if any(
            previous.get(key) != item.get(key)
            for key in (
                "version",
                "hash",
                "max_steps",
                "timeout",
                "provider_attempt_timeout_seconds",
                "provider_stream_idle_timeout_seconds",
                "max_model_responses",
                "max_tokens_including_cache",
            )
        ):
            raise RuntimeError(f"resume case mismatch: {item['case_id']}")


__all__ = ["build_run_manifest", "validate_resume_manifest"]
