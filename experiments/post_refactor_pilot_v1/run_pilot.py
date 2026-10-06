"""当前快照 HC08 pilot 的准备、离线检查与一次性真实执行入口。"""

# ruff: noqa: E402  # 直运行入口先固定仓库导入根，再加载仓库模块

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import platform
import sys
from dataclasses import asdict, dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from evals.coding_capability_v1.attribution import (
    aggregate_attribution,
    write_trial_attribution,
)
from evals.coding_capability_v1.cli import CODING_TOOLS
from evals.coding_capability_v1.grader import validate_case
from evals.coding_capability_v1.loader import (
    LoadedCapabilityCase,
    case_hash,
    discover_hc_v2_test_cases,
)
from evals.coding_capability_v1.provenance import (
    evaluation_protocol_hash,
    runtime_baseline_hash,
)
from evals.coding_capability_v1.report import aggregate_trials, render_markdown_report
from evals.coding_capability_v1.run_manifest import build_run_manifest
from evals.coding_capability_v1.runner import run_trial
from evals.coding_capability_v1.schema import CapabilityTrialResult
from evals.kama_eval.agent.direct_subprocess import DirectSubprocessAgentAdapter

from kama_claude.core.config import get_config
from kama_claude.core.context import DEFAULT_AGENT_SYSTEM_PROMPT

RUNNER_RELATIVE_PATH = "experiments/post_refactor_pilot_v1/run_pilot.py"
DEFAULT_PLAN_PATH = PROJECT_ROOT / RUNNER_RELATIVE_PATH.replace("run_pilot.py", "pilot_plan.json")
DEFAULT_OUTPUT_ROOT = PROJECT_ROOT / "eval_output"
# 实验级 live 占用记录固定在 runner 目录，避免更换输出目录绕过单次授权。
LIVE_LAUNCH_RECORD_PATH = Path(__file__).resolve().with_name("live_launch.json")
PLAN_SCHEMA_VERSION = 1
PLAN_REVISION = 4


@dataclass(frozen=True)
class PilotProtocol:
    """HC08 当前快照协议；预算与授权参数的唯一权威来源。"""

    experiment_id: str = "post-refactor-pilot-v1"
    case_id: str = "HC08"
    model: str = "deepseek-flash"
    provider: str = "anthropic"
    tool_profile: str = "coding-no-subagent"
    max_steps: int = 55
    wall_timeout_seconds: int = 480
    max_model_responses: int = 55
    max_tokens_including_cache: int = 1_440_000
    launch_count: int = 1
    retry_count: int = 0
    provider_attempt_timeout_seconds: float | None = None
    provider_stream_idle_timeout_seconds: float | None = None
    oracle_runs: int = 5


PILOT = PilotProtocol()


# 计算文件字节的稳定 SHA-256 身份。
def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


# 计算不含自身指纹的规范化计划身份。
def _plan_fingerprint(plan: dict[str, Any]) -> str:
    payload = {key: value for key, value in plan.items() if key != "plan_fingerprint"}
    encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


# 将对象写成新目录内可复核的 UTF-8 JSON 文件。
def _write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=False) + "\n",
        encoding="utf-8",
    )


# 以独占创建方式落盘计划或一次启动标记，拒绝覆盖已有事实。
def _write_exclusive_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8") as stream:
        json.dump(payload, stream, ensure_ascii=False, indent=2)
        stream.write("\n")


# 返回相对于仓库根的稳定路径，避免计划记录临时绝对路径。
def _relative_project_path(path: Path) -> str:
    return path.resolve().relative_to(PROJECT_ROOT.resolve()).as_posix()


# 统一读取环境中的 provider 选择，不把端点或凭据值写入证据。
def _provider_name() -> str:
    return os.environ.get("KAMA_LLM_PROVIDER", "anthropic").lower()


# 只记录必要凭据是否存在，不记录密钥内容。
def _credential_presence(provider: str) -> dict[str, bool]:
    key_name = "OPENAI_API_KEY" if provider == "openai" else "ANTHROPIC_API_KEY"
    return {key_name: bool(os.environ.get(key_name))}


# 对可能影响 Provider 路由的端点只保存短指纹，不暴露 URL。
def _endpoint_fingerprints() -> dict[str, str | None]:
    names = ("ANTHROPIC_BASE_URL", "OPENAI_BASE_URL")
    return {
        name: hashlib.sha256(os.environ[name].encode("utf-8")).hexdigest()[:16]
        if os.environ.get(name) is not None
        else None
        for name in names
    }


# 把枚举配置转为不含实现对象的稳定值。
def _enum_value(value: object) -> str:
    raw = getattr(value, "value", value)
    return str(raw)


# 提取实际会影响 Agent 行为的配置子集，排除日志与敏感 MCP 环境。
def _behavior_config(config: Any, provider: str) -> dict[str, Any]:
    return {
        "provider": provider,
        "llm": {
            "default_model": config.llm.default_model,
            "router": config.llm.router,
        },
        "agent": asdict(config.agent),
        "permission": {
            "mode": _enum_value(config.permission.mode),
            "timeout_s": config.permission.timeout_s,
        },
        "compaction": asdict(config.compaction),
        "actions": asdict(config.actions),
    }


# 生成包含有效预算的内存 case 副本，保持冻结 case.yaml 与资产字节不变。
def _effective_case(loaded: LoadedCapabilityCase) -> LoadedCapabilityCase:
    effective = loaded.case.model_copy(
        update={
            "max_steps": PILOT.max_steps,
            "timeout": PILOT.wall_timeout_seconds,
            "provider_attempt_timeout_seconds": PILOT.provider_attempt_timeout_seconds,
            "provider_stream_idle_timeout_seconds": PILOT.provider_stream_idle_timeout_seconds,
        }
    )
    return replace(loaded, case=effective)


# 从冻结 HC-v2-test 题本中选择唯一的 HC08。
def _load_hc08() -> LoadedCapabilityCase:
    matches = [
        loaded for loaded in discover_hc_v2_test_cases() if loaded.case.case_id == PILOT.case_id
    ]
    if len(matches) != 1:
        raise RuntimeError(f"expected exactly one {PILOT.case_id} case, found {len(matches)}")
    return matches[0]


# 返回执行器、manifest 和报告共同使用的有效预算字段。
def _effective_budget(loaded: LoadedCapabilityCase) -> dict[str, int | float | None]:
    case = loaded.case
    return {
        "max_steps": case.max_steps,
        "wall_timeout_seconds": case.timeout,
        "provider_attempt_timeout_seconds": case.provider_attempt_timeout_seconds,
        "provider_stream_idle_timeout_seconds": case.provider_stream_idle_timeout_seconds,
        "max_model_responses": PILOT.max_model_responses,
        "max_tokens_including_cache": PILOT.max_tokens_including_cache,
    }


# 返回实际运行模式使用的模型额度字段；live 才启用 token ceiling。
def _enforced_model_budget(offline: bool) -> dict[str, int | None]:
    return {
        "max_model_responses": PILOT.max_model_responses,
        "max_tokens_including_cache": (
            None if offline else PILOT.max_tokens_including_cache
        ),
    }


# 取出 build_run_manifest 中应在执行前保持不变的身份字段。
def _manifest_identity(manifest: dict[str, Any]) -> dict[str, Any]:
    return {
        key: manifest.get(key)
        for key in (
            "python",
            "model",
            "provider",
            "runtime_baseline_hash",
            "evaluation_protocol_hash",
            "tool_profile",
            "budget",
            "timeout_policy",
            "model_budget_policy",
            "cases",
        )
    }


# 构造统一预算、工具和提示身份下的既有 run manifest。
def _build_manifest(
    loaded: LoadedCapabilityCase,
    run_id: str,
    *,
    enforced_max_tokens: int | None = PILOT.max_tokens_including_cache,
) -> dict[str, Any]:
    return build_run_manifest(
        [loaded],
        run_id=run_id,
        trial_counts={PILOT.case_id: PILOT.launch_count},
        timeout_policy={
            "provider_attempt_timeout_seconds": PILOT.provider_attempt_timeout_seconds,
            "provider_stream_idle_timeout_seconds": PILOT.provider_stream_idle_timeout_seconds,
        },
        model_budget_policy={
            "max_model_responses": PILOT.max_model_responses,
            "max_tokens_including_cache": enforced_max_tokens,
        },
    )


# 准备 HC08 当前快照计划，并先完成一次五次 oracle/preflight gate。
def build_plan() -> dict[str, Any]:
    config = get_config()
    provider = _provider_name()
    if config.llm.default_model != PILOT.model:
        raise RuntimeError(
            f"authorized model mismatch: expected {PILOT.model}, got {config.llm.default_model}"
        )
    if provider != PILOT.provider:
        raise RuntimeError(
            f"authorized provider mismatch: expected {PILOT.provider}, got {provider}"
        )

    original = _load_hc08()
    effective = _effective_case(original)
    preflight = validate_case(effective, oracle_runs=PILOT.oracle_runs)
    if not preflight.valid:
        raise RuntimeError(
            "HC08 preflight gate failed: "
            + json.dumps(preflight.model_dump(), ensure_ascii=False, sort_keys=True)
        )

    runtime_hash = runtime_baseline_hash(PROJECT_ROOT)
    evaluator_hash = evaluation_protocol_hash(PROJECT_ROOT)
    runner_hash = _sha256_file(Path(__file__).resolve())
    prompt_hash = hashlib.sha256(DEFAULT_AGENT_SYSTEM_PROMPT.encode("utf-8")).hexdigest()
    manifest = _build_manifest(effective, f"{PILOT.experiment_id}-{PILOT.case_id}")
    original_budget = _effective_budget(original)
    effective_budget = _effective_budget(effective)
    plan: dict[str, Any] = {
        "schema_version": PLAN_SCHEMA_VERSION,
        "plan_revision": PLAN_REVISION,
        "experiment_id": PILOT.experiment_id,
        "plan_id": f"{PILOT.experiment_id}-{PILOT.case_id}",
        "status": "PREPARED_NOT_RUN",
        "created_at": datetime.now(UTC).isoformat(),
        "protocol": asdict(PILOT),
        "protocol_lineage": "new_current_snapshot_protocol_not_R5_equivalent",
        "source_code": {
            "runtime_baseline_hash": runtime_hash,
            "evaluation_protocol_hash": evaluator_hash,
            "runner_path": RUNNER_RELATIVE_PATH,
            "runner_sha256": runner_hash,
        },
        "environment": {
            "python_version": platform.python_version(),
            "platform": platform.platform(),
            "model": config.llm.default_model,
            "provider": provider,
            "tool_profile": PILOT.tool_profile,
        },
        "case": {
            "case_id": PILOT.case_id,
            "case_dir": _relative_project_path(original.case_dir),
            "version": original.case.version,
            "asset_case_hash": case_hash(original),
            "original_declared_budget": original_budget,
            "effective_budget": effective_budget,
            "override": (
                "in-memory model_copy plus LoadedCapabilityCase replacement; case.yaml unchanged"
            ),
        },
        "tools": {
            "profile": PILOT.tool_profile,
            "names": list(CODING_TOOLS),
            "subagents_allowed": False,
        },
        "effective_config": {
            "values": _behavior_config(config, provider),
            "sha256": hashlib.sha256(
                json.dumps(
                    _behavior_config(config, provider),
                    ensure_ascii=False,
                    sort_keys=True,
                    separators=(",", ":"),
                ).encode("utf-8")
            ).hexdigest(),
        },
        "prompt": {
            "default_agent_system_prompt_sha256": prompt_hash,
            "arm": "default",
            "appendix_sha256": hashlib.sha256(b"").hexdigest(),
        },
        "credential_presence_at_prepare": _credential_presence(provider),
        "endpoint_fingerprints_at_prepare": _endpoint_fingerprints(),
        "preflight_gate": preflight.model_dump(),
        "run_manifest": manifest,
        "run_manifest_identity": _manifest_identity(manifest),
        "prepare_real_api_called": False,
        "output_policy": {
            "fresh_output_required": True,
            "live_launch_count": PILOT.launch_count,
            "live_retry_count": PILOT.retry_count,
            "offline_output_prefix": "post-refactor-pilot-v1-offline-",
            "offline_and_live_outputs_must_be_separate": True,
        },
    }
    plan["plan_fingerprint"] = _plan_fingerprint(plan)
    return plan


# 独占创建最终计划文件，禁止覆盖已登记版本。
def prepare_plan(plan_path: Path) -> dict[str, Any]:
    plan = build_plan()
    if plan_path.exists():
        raise RuntimeError(f"plan already exists; choose a new --plan path: {plan_path}")
    _write_exclusive_json(plan_path, plan)
    return plan


# 读取并验证计划自身指纹，拒绝被修改的或非准备态计划。
def _load_plan(plan_path: Path) -> dict[str, Any]:
    try:
        payload = json.loads(plan_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"cannot read pilot plan: {plan_path}") from exc
    if not isinstance(payload, dict):
        raise RuntimeError("pilot plan must be a JSON object")
    if payload.get("schema_version") != PLAN_SCHEMA_VERSION:
        raise RuntimeError("unsupported pilot plan schema")
    if payload.get("plan_revision") != PLAN_REVISION:
        raise RuntimeError("pilot plan revision is superseded; prepare a new explicit version")
    if payload.get("status") != "PREPARED_NOT_RUN":
        raise RuntimeError("pilot plan is not in PREPARED_NOT_RUN state")
    expected = payload.get("plan_fingerprint")
    if not isinstance(expected, str) or expected != _plan_fingerprint(payload):
        raise RuntimeError("pilot plan fingerprint mismatch")
    return payload


# 在任何 adapter/provider 运行前核对当前源码、配置、题本和预算身份。
def validate_plan(plan_path: Path) -> tuple[dict[str, Any], LoadedCapabilityCase, dict[str, Any]]:
    plan = _load_plan(plan_path)
    if (
        plan.get("protocol") != asdict(PILOT)
        or plan.get("protocol_lineage") != "new_current_snapshot_protocol_not_R5_equivalent"
    ):
        raise RuntimeError("pilot plan protocol differs from the authorized HC08 protocol")

    original = _load_hc08()
    loaded = _effective_case(original)
    source = plan.get("source_code")
    if not isinstance(source, dict):
        raise RuntimeError("pilot plan source identity is missing")
    current_source = {
        "runtime_baseline_hash": runtime_baseline_hash(PROJECT_ROOT),
        "evaluation_protocol_hash": evaluation_protocol_hash(PROJECT_ROOT),
        "runner_path": RUNNER_RELATIVE_PATH,
        "runner_sha256": _sha256_file(Path(__file__).resolve()),
    }
    if source != current_source:
        raise RuntimeError("pilot plan source identity mismatch")

    config = get_config()
    provider = _provider_name()
    environment = plan.get("environment")
    if not isinstance(environment, dict) or environment.get("model") != config.llm.default_model:
        raise RuntimeError("pilot plan model identity mismatch")
    if environment.get("provider") != provider:
        raise RuntimeError("pilot plan provider identity mismatch")
    if environment.get("model") != PILOT.model or provider != PILOT.provider:
        raise RuntimeError("current model/provider are outside the authorized protocol")
    if (
        environment.get("python_version") != platform.python_version()
        or environment.get("platform") != platform.platform()
    ):
        raise RuntimeError("pilot plan Python identity mismatch")

    tools = plan.get("tools")
    if (
        not isinstance(tools, dict)
        or tools.get("profile") != PILOT.tool_profile
        or tools.get("names") != list(CODING_TOOLS)
        or tools.get("subagents_allowed") is not False
    ):
        raise RuntimeError("pilot plan tool identity mismatch")

    case_data = plan.get("case")
    if not isinstance(case_data, dict):
        raise RuntimeError("pilot plan case identity is missing")
    if case_data.get("case_id") != PILOT.case_id:
        raise RuntimeError("pilot plan case selection mismatch")
    if (
        case_data.get("case_dir") != _relative_project_path(original.case_dir)
        or case_data.get("version") != original.case.version
        or case_data.get("original_declared_budget") != _effective_budget(original)
    ):
        raise RuntimeError("pilot plan original case identity mismatch")
    if case_data.get("asset_case_hash") != case_hash(loaded):
        raise RuntimeError("pilot plan case asset hash mismatch")
    if case_data.get("effective_budget") != _effective_budget(loaded):
        raise RuntimeError("pilot plan effective budget mismatch")

    expected_config = plan.get("effective_config")
    current_values = _behavior_config(config, provider)
    current_config = {
        "values": current_values,
        "sha256": hashlib.sha256(
            json.dumps(
                current_values, ensure_ascii=False, sort_keys=True, separators=(",", ":")
            ).encode("utf-8")
        ).hexdigest(),
    }
    if expected_config != current_config:
        raise RuntimeError("pilot plan effective configuration mismatch")

    prompt = plan.get("prompt")
    current_prompt_hash = hashlib.sha256(DEFAULT_AGENT_SYSTEM_PROMPT.encode("utf-8")).hexdigest()
    if (
        not isinstance(prompt, dict)
        or prompt.get("default_agent_system_prompt_sha256") != current_prompt_hash
        or prompt.get("arm") != "default"
        or prompt.get("appendix_sha256") != hashlib.sha256(b"").hexdigest()
    ):
        raise RuntimeError("pilot plan system prompt identity mismatch")
    if plan.get("endpoint_fingerprints_at_prepare") != _endpoint_fingerprints():
        raise RuntimeError("pilot plan endpoint fingerprint mismatch")

    manifest = _build_manifest(loaded, "pilot-plan-identity-check")
    if plan.get("run_manifest_identity") != _manifest_identity(manifest):
        raise RuntimeError("pilot plan run manifest identity mismatch")
    return plan, loaded, manifest


# 确认输出目录是新的，允许空目录但拒绝任何既有证据或启动痕迹。
def _ensure_fresh_output(output_dir: Path) -> None:
    if output_dir.exists() and not output_dir.is_dir():
        raise RuntimeError(f"output path is not a directory: {output_dir}")
    if output_dir.exists() and any(output_dir.iterdir()):
        raise RuntimeError(f"output directory is not fresh: {output_dir}")
    output_dir.mkdir(parents=True, exist_ok=True)


# 记录一次离线或真实启动事实；live 同时占用固定实验记录，失败后也不允许重试。
def _write_launch_record(output_dir: Path, plan: dict[str, Any], mode: str) -> None:
    if mode not in {"offline", "live"}:
        raise ValueError(f"unknown launch mode: {mode}")
    marker_name = "offline_launch.json" if mode == "offline" else "launch.json"
    record = {
        "mode": mode,
        "launch_count": PILOT.launch_count,
        "retry_count": PILOT.retry_count,
        "plan_fingerprint": plan["plan_fingerprint"],
        "output_dir": str(output_dir.resolve()),
        "real_api_called": False if mode == "offline" else "unknown",
        "launched_at": datetime.now(UTC).isoformat(),
    }
    if mode == "live":
        # 先占用固定记录，再写输出副本；任一后续异常都保留占用事实，禁止未知结果重试。
        _write_exclusive_json(LIVE_LAUNCH_RECORD_PATH, record)
    _write_exclusive_json(output_dir / marker_name, record)


# 为执行批次保存既有 manifest 与请求边界的同一份有效预算。
def _write_run_identity(
    output_dir: Path,
    loaded: LoadedCapabilityCase,
    plan: dict[str, Any],
    *,
    offline: bool,
) -> None:
    enforced_budget = _enforced_model_budget(offline)
    manifest = _build_manifest(
        loaded,
        output_dir.name,
        enforced_max_tokens=enforced_budget["max_tokens_including_cache"],
    )
    if not offline and _manifest_identity(manifest) != plan.get("run_manifest_identity"):
        raise RuntimeError("current run manifest identity differs from the pilot plan")
    _write_json(output_dir / "run_manifest.json", manifest)
    _write_json(
        output_dir / "request_contract.json",
        {
            "case_id": PILOT.case_id,
            "tool_profile": PILOT.tool_profile,
            "tool_whitelist": list(CODING_TOOLS),
            "limits": {
                "max_steps": loaded.case.max_steps,
                "timeout_seconds": loaded.case.timeout,
                "provider_attempt_timeout_seconds": loaded.case.provider_attempt_timeout_seconds,
                "provider_stream_idle_timeout_seconds": (
                    loaded.case.provider_stream_idle_timeout_seconds
                ),
                **enforced_budget,
            },
            "protocol_budget": {
                **_enforced_model_budget(False),
            },
            "offline_budget_note": (
                "scripted replay provides no usage fields; offline linkage disables only the "
                "token ceiling and never represents a live capability result"
                if offline
                else None
            ),
            "plan_fingerprint": plan["plan_fingerprint"],
            "system_prompt_sha256": plan["prompt"]["default_agent_system_prompt_sha256"],
        },
    )


# 构造现有 DirectSubprocessAgentAdapter，并只传入已登记的预算与工具。
def _build_adapter(
    plan: dict[str, Any], *, offline: bool = False
) -> DirectSubprocessAgentAdapter:
    prompt_hash = plan["prompt"]["default_agent_system_prompt_sha256"]
    return DirectSubprocessAgentAdapter(
        tool_whitelist=list(CODING_TOOLS),
        provider_attempt_timeout_seconds=PILOT.provider_attempt_timeout_seconds,
        provider_stream_idle_timeout_seconds=PILOT.provider_stream_idle_timeout_seconds,
        **_enforced_model_budget(offline),
        prompt_evidence={
            "experiment_id": PILOT.experiment_id,
            "arm": "default",
            "registered_prompt_sha256": prompt_hash,
            "appendix_sha256": hashlib.sha256(b"").hexdigest(),
        },
    )


# 运行一次 trial；离线模式临时启用既有 scripted replay 并在结束后恢复环境。
async def _run_once(
    loaded: LoadedCapabilityCase,
    plan: dict[str, Any],
    output_dir: Path,
    *,
    offline: bool,
) -> CapabilityTrialResult:
    previous = os.environ.get("KAMA_TEST_LLM")
    if offline:
        os.environ["KAMA_TEST_LLM"] = "scripted"
    try:
        return await run_trial(
            loaded,
            _build_adapter(plan, offline=offline),
            output_dir,
            0,
            evaluation_protocol_digest=plan["source_code"]["evaluation_protocol_hash"],
        )
    finally:
        if offline:
            if previous is None:
                os.environ.pop("KAMA_TEST_LLM", None)
            else:
                os.environ["KAMA_TEST_LLM"] = previous


# 将不完整 usage 保守呈现为 unknown，不把缺失分项填零当作真实用量。
def _usage_payload(trial_dir: Path) -> dict[str, Any]:
    result_path = trial_dir / "result.json"
    if not result_path.is_file():
        return {
            "input_tokens": "unknown",
            "output_tokens": "unknown",
            "cache_read_tokens": "unknown",
            "cache_creation_tokens": "unknown",
            "provider_response_count": "unknown",
            "total_tokens_including_cache": "unknown",
            "token_usage_complete": False,
        }
    try:
        # 只读复用已有 HC-v2 usage 对账实现，不修改其历史预算全局状态。
        from scripts.run_hc_v2_budgeted import read_trial_usage

        usage = read_trial_usage(result_path)
    except (OSError, json.JSONDecodeError, ValueError):
        usage = None
    if usage is None:
        return {
            "input_tokens": "unknown",
            "output_tokens": "unknown",
            "cache_read_tokens": "unknown",
            "cache_creation_tokens": "unknown",
            "provider_response_count": "unknown",
            "total_tokens_including_cache": "unknown",
            "token_usage_complete": False,
        }
    payload = usage.as_dict()
    if payload["token_usage_complete"] and payload["provider_response_count"] > 0:
        return payload
    return {
        "input_tokens": "unknown",
        "output_tokens": "unknown",
        "cache_read_tokens": "unknown",
        "cache_creation_tokens": "unknown",
        "provider_response_count": (
            payload["provider_response_count"]
            if payload["provider_response_count"]
            else "unknown"
        ),
        "total_tokens_including_cache": "unknown",
        "token_usage_complete": False,
    }


# 汇总评分、归因、轨迹、walltime 与源码修改后验证事实。
def _build_report(
    output_dir: Path,
    plan_path: Path,
    plan: dict[str, Any],
    result: CapabilityTrialResult,
    *,
    mode: str,
) -> dict[str, Any]:
    trial_dir = output_dir / PILOT.case_id / "trial-1"
    attribution = write_trial_attribution(trial_dir, result.model_dump())
    aggregate = aggregate_trials([result]).model_dump()
    attribution_aggregate = aggregate_attribution([attribution])
    grader = result.grader
    four_gates: dict[str, bool | str] = {
        "target": grader.target.passed if grader is not None else "unknown",
        "regression": grader.regression.passed if grader is not None else "unknown",
        "hidden": grader.hidden.passed if grader is not None else "unknown",
        "workspace": grader.workspace_valid if grader is not None else "unknown",
    }
    trial_manifest: dict[str, Any] = {}
    trial_manifest_path = trial_dir / "trial_manifest.json"
    if trial_manifest_path.is_file():
        try:
            raw_manifest = json.loads(trial_manifest_path.read_text(encoding="utf-8"))
            if isinstance(raw_manifest, dict):
                trial_manifest = raw_manifest
        except json.JSONDecodeError:
            trial_manifest = {}
    identity_consistent = bool(
        trial_manifest
        and trial_manifest.get("case_hash") == plan["case"]["asset_case_hash"]
        and trial_manifest.get("evaluation_protocol_hash")
        == plan["source_code"]["evaluation_protocol_hash"]
        and trial_manifest.get("runtime_baseline_hash")
        == plan["source_code"]["runtime_baseline_hash"]
        and trial_manifest.get("max_steps") == plan["case"]["effective_budget"]["max_steps"]
        and trial_manifest.get("timeout")
        == plan["case"]["effective_budget"]["wall_timeout_seconds"]
        and trial_manifest.get("model_budget_policy") == _enforced_model_budget(mode == "offline")
    )
    metrics = result.metrics
    verification = {
        "verification_interval_unit": "trace_records",
        "mutation_to_first_successful_verify_trace_record_delta": metrics.get(
            "mutation_to_first_successful_verify_trace_record_delta", "unknown"
        ),
        "verified_after_mutation": metrics.get("verified_after_mutation", "unknown"),
        "verified_after_last_mutation": metrics.get("verified_after_last_mutation", "unknown"),
        "first_source_modification_before_usage": "unknown",
        "final_source_modification_after_usage": "unknown",
    }
    required_artifacts = {
        "worker_manifest": (trial_dir / "manifest.json").is_file(),
        "external_grader": (trial_dir / "grader.json").is_file() and grader is not None,
        "trial_result": (trial_dir / "result.json").is_file(),
        "diagnostics": (trial_dir / "execution_diagnostics.jsonl").is_file(),
        "trace_archive": (trial_dir / "trace_summary.json").is_file(),
    }
    chain_gate = {
        "worker_to_external_grader_to_archive": all(required_artifacts.values()),
        "required_artifacts": required_artifacts,
        "score_is_truthful": result.score_status == "SCORED" and grader is not None,
        "real_api_called": False if mode == "offline" else "unknown",
        "capability_score_eligible": False if mode == "offline" else True,
    }
    usage = _usage_payload(trial_dir)
    report: dict[str, Any] = {
        "schema_version": 1,
        "experiment_id": PILOT.experiment_id,
        "mode": mode,
        "protocol_lineage": "new_current_snapshot_protocol_not_R5_equivalent",
        "real_api_called": False if mode == "offline" else "unknown",
        "capability_score_eligible": False if mode == "offline" else True,
        "plan_path": str(plan_path.resolve()),
        "plan_fingerprint": plan["plan_fingerprint"],
        "launch_count": PILOT.launch_count,
        "retry_count": PILOT.retry_count,
        "identity": {
            "checks_before_launch": "PASS",
            "trial_manifest_consistent": identity_consistent,
            "runtime_baseline_hash": plan["source_code"]["runtime_baseline_hash"],
            "evaluation_protocol_hash": plan["source_code"]["evaluation_protocol_hash"],
            "case_asset_hash": plan["case"]["asset_case_hash"],
            "runner_sha256": plan["source_code"]["runner_sha256"],
            "python_version": plan["environment"]["python_version"],
            "model": plan["environment"]["model"],
            "provider": plan["environment"]["provider"],
            "tool_profile": plan["tools"]["profile"],
            "effective_budget": plan["case"]["effective_budget"],
            "protocol_model_budget": _enforced_model_budget(False),
            "enforced_model_budget": _enforced_model_budget(mode == "offline"),
            "offline_budget_note": (
                "scripted replay has no usage fields; token ceiling is disabled only for this "
                "linkage check"
                if mode == "offline"
                else None
            ),
        },
        "score": {
            "classification": result.classification,
            "score_status": result.score_status,
            "execution_outcome": result.execution_outcome,
            "root_cause": result.root_cause,
            "four_gates": four_gates,
            "failure_type": result.failure_type or "unknown",
        },
        "usage": usage,
        "walltime_seconds": attribution.get("wall_duration", "unknown"),
        "provider_response_count": usage.get("provider_response_count", "unknown"),
        "source_modification_and_verification": verification,
        "trace_metrics": {
            key: metrics.get(key, "unknown")
            for key in (
                "tool_calls",
                "mutation_calls",
                "workspace_changed_file_count",
                "bash_observed_changed_file_count",
                "verification_calls",
                "successful_verification_calls",
            )
        },
        "chain_gate": chain_gate,
        "artifact_dir": str(trial_dir.resolve()),
        "attribution": attribution,
        "attribution_aggregate": attribution_aggregate,
        "aggregate": aggregate,
    }
    _write_json(output_dir / "trials.json", [result.model_dump()])
    _write_json(output_dir / "summary.json", aggregate)
    _write_json(output_dir / "attribution_summary.json", attribution_aggregate)
    _write_json(output_dir / "report.json", report)
    markdown = render_markdown_report([result], [attribution])
    markdown += "\n## Pilot protocol evidence\n\n"
    markdown += f"- mode: `{mode}`\n"
    markdown += f"- real_api_called: `{report['real_api_called']}`\n"
    markdown += f"- capability_score_eligible: `{report['capability_score_eligible']}`\n"
    markdown += f"- plan_fingerprint: `{report['plan_fingerprint']}`\n"
    markdown += f"- trial_manifest_consistent: `{identity_consistent}`\n"
    markdown += f"- chain_gate: `{chain_gate['worker_to_external_grader_to_archive']}`\n"
    markdown += "- verification interval unit: `trace_records`\n"
    (output_dir / "report.md").write_text(markdown, encoding="utf-8")
    return report


# 执行离线 scripted worker→grader→artifact 链路，明确不纳入能力结论。
def offline_check(plan_path: Path, output_dir: Path | None = None) -> dict[str, Any]:
    plan, loaded, _ = validate_plan(plan_path)
    if output_dir is None:
        output_dir = DEFAULT_OUTPUT_ROOT / (
            f"post-refactor-pilot-v1-offline-{plan['plan_fingerprint'][:12]}"
        )
    _ensure_fresh_output(output_dir)
    _write_run_identity(output_dir, loaded, plan, offline=True)
    _write_launch_record(output_dir, plan, "offline")
    result = asyncio.run(_run_once(loaded, plan, output_dir, offline=True))
    return _build_report(output_dir, plan_path, plan, result, mode="offline")


# 执行计划登记的唯一真实 trial，拒绝 scripted provider、凭据缺失和旧输出。
def execute(plan_path: Path, output_dir: Path | None = None) -> dict[str, Any]:
    plan, loaded, _ = validate_plan(plan_path)
    test_mode = os.environ.get("KAMA_TEST_LLM")
    if test_mode:
        raise RuntimeError("execute refuses KAMA_TEST_LLM test mode")
    provider = plan["environment"]["provider"]
    credentials = _credential_presence(provider)
    if not all(credentials.values()):
        raise RuntimeError("execute requires the authorized provider credential to be present")
    if output_dir is None:
        output_dir = DEFAULT_OUTPUT_ROOT / (
            f"post-refactor-pilot-v1-live-{plan['plan_fingerprint'][:12]}"
        )
    _ensure_fresh_output(output_dir)
    _write_launch_record(output_dir, plan, "live")
    _write_run_identity(output_dir, loaded, plan, offline=False)
    result = asyncio.run(_run_once(loaded, plan, output_dir, offline=False))
    return _build_report(output_dir, plan_path, plan, result, mode="live")


# 构造只允许显式选择一种模式的 pilot 命令行参数。
def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="post-refactor-pilot-v1")
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument("--prepare", action="store_true", help="运行 HC08 preflight 并登记新计划")
    modes.add_argument("--offline-check", action="store_true", help="运行既有 scripted 离线链路")
    modes.add_argument("--execute", action="store_true", help="按已登记计划执行唯一真实 trial")
    parser.add_argument("--plan", type=Path, default=DEFAULT_PLAN_PATH)
    parser.add_argument("--output", type=Path)
    return parser


# 解析模式并输出机器可读结果；默认不会启动任何 trial。
def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    try:
        if args.prepare:
            plan = prepare_plan(args.plan)
            print(
                json.dumps(
                    {"plan_path": str(args.plan.resolve()), **plan},
                    ensure_ascii=False,
                    indent=2,
                )
            )
        elif args.offline_check:
            report = offline_check(args.plan, args.output)
            print(json.dumps(report, ensure_ascii=False, indent=2))
        else:
            report = execute(args.plan, args.output)
            print(json.dumps(report, ensure_ascii=False, indent=2))
    except (OSError, RuntimeError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
