"""post-refactor HC08 pilot 的计划、身份与一次性启动契约测试。"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import pytest
from evals.coding_capability_v1 import schema as capability_schema
from evals.coding_capability_v1.schema import CapabilityTrialResult, GraderResult, PreflightResult
from experiments.post_refactor_pilot_v1 import run_pilot as pilot


# 构造不依赖 pytest 子进程的全通过 preflight 替身。
def _valid_preflight() -> PreflightResult:
    return PreflightResult(
        case_id=pilot.PILOT.case_id,
        valid=True,
        baseline_target_fails=True,
        baseline_regression_passes=True,
        oracle_runs_passed=pilot.PILOT.oracle_runs,
        oracle_runs_required=pilot.PILOT.oracle_runs,
        workspace_isolation=True,
        hidden_isolation=True,
        nop_rejected=True,
    )


# 在临时路径登记一份真实身份字段完整的测试计划。
def _make_plan(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> tuple[Path, dict[str, Any]]:
    monkeypatch.setattr(pilot, "validate_case", lambda loaded, oracle_runs: _valid_preflight())
    plan = pilot.build_plan()
    plan_path = tmp_path / "pilot_plan.json"
    pilot._write_exclusive_json(plan_path, plan)
    return plan_path, plan


# 构造一个能被报告器识别的确定性评分结果。
def _fake_result(output_dir: Path) -> CapabilityTrialResult:
    group = capability_schema.TestGroupResult(passed=True, returncode=0)
    grader = GraderResult(
        target=group,
        regression=group,
        hidden=group,
        workspace_valid=True,
    )
    return CapabilityTrialResult(
        case_id=pilot.PILOT.case_id,
        trial_id="trial-1",
        classification="FULL",
        agent_status="success",
        grader=grader,
        artifact_dir=str(output_dir / pilot.PILOT.case_id / "trial-1"),
        execution_outcome="COMPLETED",
        root_cause="NONE",
        execution_root_cause="NONE",
        score_status="SCORED",
    )


# 为报告路径写入最小的 worker、grader、trace 与 manifest 产物。
def _write_fake_artifacts(
    output_dir: Path,
    plan: dict[str, Any],
    result: CapabilityTrialResult,
) -> None:
    trial_dir = output_dir / pilot.PILOT.case_id / "trial-1"
    trial_dir.mkdir(parents=True, exist_ok=True)
    budget = plan["case"]["effective_budget"]
    (trial_dir / "trial_manifest.json").write_text(
        json.dumps(
            {
                "case_hash": plan["case"]["asset_case_hash"],
                "evaluation_protocol_hash": plan["source_code"]["evaluation_protocol_hash"],
                "runtime_baseline_hash": plan["source_code"]["runtime_baseline_hash"],
                "max_steps": budget["max_steps"],
                "timeout": budget["wall_timeout_seconds"],
                "model_budget_policy": {
                    "max_model_responses": pilot.PILOT.max_model_responses,
                    "max_tokens_including_cache": pilot.PILOT.max_tokens_including_cache,
                },
            }
        ),
        encoding="utf-8",
    )
    for name in (
        "manifest.json",
        "grader.json",
        "execution_diagnostics.jsonl",
        "trace_summary.json",
    ):
        (trial_dir / name).write_text("{}\n", encoding="utf-8")
    (trial_dir / "result.json").write_text(
        result.model_dump_json(indent=2) + "\n", encoding="utf-8"
    )


# 功能：验证有效预算只改变内存 case，冻结 case 资产哈希和原声明保持不变。
# 设计：直接比较原副本与 model_copy/replacement 结果，避免通过文件写入间接证明隔离。
def test_effective_case_override_is_in_memory_only() -> None:
    original = pilot._load_hc08()
    effective = pilot._effective_case(original)

    assert original.case.max_steps == 34
    assert original.case.timeout == 120
    assert effective.case.max_steps == pilot.PILOT.max_steps
    assert effective.case.timeout == pilot.PILOT.wall_timeout_seconds
    assert effective.case_dir == original.case_dir
    assert pilot.case_hash(original) == pilot.case_hash(effective)


# 功能：验证准备路径只跑 gate 和写计划，不实例化或调用真实 provider。
# 设计：把 preflight 替换成固定 PASS，并让 DirectSubprocessAgentAdapter 变成哨兵；准备完成即证明未触发 provider。
def test_prepare_does_not_construct_provider(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(pilot, "validate_case", lambda loaded, oracle_runs: _valid_preflight())

    def fail_if_constructed(*args: object, **kwargs: object) -> None:
        raise AssertionError("provider adapter must not be constructed during prepare")

    monkeypatch.setattr(pilot, "DirectSubprocessAgentAdapter", fail_if_constructed)
    plan_path = tmp_path / "plan.json"
    plan = pilot.prepare_plan(plan_path)

    assert plan_path.is_file()
    assert plan["prepare_real_api_called"] is False
    assert plan["protocol"]["max_tokens_including_cache"] == 1_440_000


# 功能：验证 runtime/evaluator/case/runner 任一源码身份变化在 provider 前被拒绝。
# 设计：逐项重签计划指纹后调用统一校验，确认拒绝来自身份契约而非 JSON 自身损坏。
@pytest.mark.parametrize(
    "identity_key",
    ["runtime_baseline_hash", "evaluation_protocol_hash", "runner_sha256"],
)
def test_source_identity_change_rejected_before_provider(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    identity_key: str,
) -> None:
    plan_path, plan = _make_plan(monkeypatch, tmp_path)
    changed = json.loads(plan_path.read_text(encoding="utf-8"))
    changed["source_code"][identity_key] = "0" * 64
    changed["plan_fingerprint"] = pilot._plan_fingerprint(changed)
    plan_path.write_text(json.dumps(changed, indent=2), encoding="utf-8")

    with pytest.raises(RuntimeError, match="source identity mismatch"):
        pilot.validate_plan(plan_path)
    assert plan["source_code"][identity_key] != changed["source_code"][identity_key]


# 功能：验证冻结 case 资产身份变化在 provider 前被拒绝。
# 设计：只改计划中的资产 hash 并重算指纹，确认不会以有效预算覆盖题本身份变化。
def test_case_asset_identity_change_rejected_before_provider(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    plan_path, _ = _make_plan(monkeypatch, tmp_path)
    changed = json.loads(plan_path.read_text(encoding="utf-8"))
    changed["case"]["asset_case_hash"] = "0" * 64
    changed["plan_fingerprint"] = pilot._plan_fingerprint(changed)
    plan_path.write_text(json.dumps(changed, indent=2), encoding="utf-8")

    with pytest.raises(RuntimeError, match="case asset hash mismatch"):
        pilot.validate_plan(plan_path)


# 功能：验证计划中的预算被增加时不会被自动接受。
# 设计：保持文件结构合法并重算计划指纹，确保测试覆盖协议值校验而非只覆盖指纹保护。
def test_budget_change_is_rejected_without_auto_accept(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    plan_path, _ = _make_plan(monkeypatch, tmp_path)
    changed = json.loads(plan_path.read_text(encoding="utf-8"))
    changed["protocol"]["max_steps"] += 1
    changed["plan_fingerprint"] = pilot._plan_fingerprint(changed)
    plan_path.write_text(json.dumps(changed, indent=2), encoding="utf-8")

    with pytest.raises(RuntimeError, match="protocol differs"):
        pilot.validate_plan(plan_path)


# 功能：验证离线检查使用既有 scripted 开关且完成后恢复调用方环境。
# 设计：mock trial 外部边界并检查模式、报告真实性与环境恢复，避免测试本身触碰真实 Provider。
def test_offline_check_is_separate_and_restores_scripted_environment(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    plan_path, plan = _make_plan(monkeypatch, tmp_path)
    live_record_path = tmp_path / "live_launch.json"
    monkeypatch.setattr(pilot, "LIVE_LAUNCH_RECORD_PATH", live_record_path)
    output_dir = tmp_path / "offline"
    calls: list[bool] = []

    async def fake_run_once(
        loaded: pilot.LoadedCapabilityCase,
        current_plan: dict[str, Any],
        current_output: Path,
        *,
        offline: bool,
    ) -> CapabilityTrialResult:
        calls.append(offline)
        result = _fake_result(current_output)
        _write_fake_artifacts(current_output, current_plan, result)
        return result

    monkeypatch.setattr(pilot, "_run_once", fake_run_once)
    monkeypatch.setenv("KAMA_TEST_LLM", "caller-value")
    report = pilot.offline_check(plan_path, output_dir)

    assert calls == [True]
    assert report["mode"] == "offline"
    assert report["real_api_called"] is False
    assert report["usage"]["input_tokens"] == "unknown"
    assert report["usage"]["token_usage_complete"] is False
    assert report["chain_gate"]["worker_to_external_grader_to_archive"] is True
    assert os.environ["KAMA_TEST_LLM"] == "caller-value"
    assert (output_dir / "offline_launch.json").is_file()
    assert not (output_dir / "launch.json").exists()
    assert not live_record_path.exists()


# 功能：验证 scripted 环境下 execute 在创建输出或启动记录前拒绝。
# 设计：设置真实 worker 使用的既有测试开关，并断言输出目录仍不存在，证明拒绝发生在 provider 边界前。
def test_execute_refuses_scripted_mode_before_launch(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    plan_path, _ = _make_plan(monkeypatch, tmp_path)
    output_dir = tmp_path / "live"
    monkeypatch.setenv("KAMA_TEST_LLM", "scripted")

    with pytest.raises(RuntimeError, match="KAMA_TEST_LLM"):
        pilot.execute(plan_path, output_dir)
    assert not output_dir.exists()


# 功能：验证首次 live 执行占用实验级记录后，更换输出目录也不能再次启动。
# 设计：替换凭据与 trial 边界为替身，确认第二次 execute 在 provider 前拒绝且只调用一次 trial。
def test_execute_is_single_use_across_output_directories(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    plan_path, plan = _make_plan(monkeypatch, tmp_path)
    live_record_path = tmp_path / "live_launch.json"
    monkeypatch.setattr(pilot, "LIVE_LAUNCH_RECORD_PATH", live_record_path)
    monkeypatch.setattr(pilot, "_credential_presence", lambda provider: {"ANTHROPIC_API_KEY": True})
    monkeypatch.delenv("KAMA_TEST_LLM", raising=False)
    calls: list[Path] = []

    async def fake_run_once(
        loaded: pilot.LoadedCapabilityCase,
        current_plan: dict[str, Any],
        current_output: Path,
        *,
        offline: bool,
    ) -> CapabilityTrialResult:
        assert offline is False
        calls.append(current_output)
        result = _fake_result(current_output)
        _write_fake_artifacts(current_output, current_plan, result)
        return result

    monkeypatch.setattr(pilot, "_run_once", fake_run_once)
    first_output = tmp_path / "live-first"
    second_output = tmp_path / "live-second"

    report = pilot.execute(plan_path, first_output)

    assert report["mode"] == "live"
    assert calls == [first_output]
    assert (first_output / "launch.json").is_file()
    record = json.loads(live_record_path.read_text(encoding="utf-8"))
    assert record["mode"] == "live"
    assert record["plan_fingerprint"] == plan["plan_fingerprint"]
    assert record["output_dir"] == str(first_output.resolve())
    assert record["launch_count"] == 1

    with pytest.raises(FileExistsError):
        pilot.execute(plan_path, second_output)
    assert calls == [first_output]


# 功能：验证首次 live trial 抛异常后仍保留实验级占用，禁止未知结果重试。
# 设计：让受控 trial 首次抛错，再用另一输出目录执行，确认固定记录和一次调用事实均保留。
def test_execute_keeps_single_use_record_after_trial_exception(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    plan_path, plan = _make_plan(monkeypatch, tmp_path)
    live_record_path = tmp_path / "live_launch.json"
    monkeypatch.setattr(pilot, "LIVE_LAUNCH_RECORD_PATH", live_record_path)
    monkeypatch.setattr(pilot, "_credential_presence", lambda provider: {"ANTHROPIC_API_KEY": True})
    monkeypatch.delenv("KAMA_TEST_LLM", raising=False)
    calls: list[Path] = []

    async def failing_run_once(
        loaded: pilot.LoadedCapabilityCase,
        current_plan: dict[str, Any],
        current_output: Path,
        *,
        offline: bool,
    ) -> CapabilityTrialResult:
        assert offline is False
        calls.append(current_output)
        raise RuntimeError("controlled trial failure")

    monkeypatch.setattr(pilot, "_run_once", failing_run_once)
    first_output = tmp_path / "live-failed"
    second_output = tmp_path / "live-retry"

    with pytest.raises(RuntimeError, match="controlled trial failure"):
        pilot.execute(plan_path, first_output)

    assert calls == [first_output]
    assert (first_output / "launch.json").is_file()
    record = json.loads(live_record_path.read_text(encoding="utf-8"))
    assert record["plan_fingerprint"] == plan["plan_fingerprint"]
    assert record["output_dir"] == str(first_output.resolve())

    with pytest.raises(FileExistsError):
        pilot.execute(plan_path, second_output)
    assert calls == [first_output]


# 功能：验证同一输出目录的启动记录只能成功写入一次且不自动重试。
# 设计：使用独占文件创建并重复调用，保留首次记录后断言第二次被拒绝。
def test_launch_record_is_single_use(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    plan_path, plan = _make_plan(monkeypatch, tmp_path)
    del plan_path
    monkeypatch.setattr(pilot, "LIVE_LAUNCH_RECORD_PATH", tmp_path / "live_launch.json")
    output_dir = tmp_path / "launch"
    pilot._ensure_fresh_output(output_dir)
    pilot._write_launch_record(output_dir, plan, "live")

    with pytest.raises(FileExistsError):
        pilot._write_launch_record(output_dir, plan, "live")
    record = json.loads((output_dir / "launch.json").read_text(encoding="utf-8"))
    assert record["launch_count"] == 1
    assert record["retry_count"] == 0


# 功能：验证已有 offline 产物会使 live 输出路径失效，禁止模式混用或覆盖。
# 设计：只放置离线启动标记再检查 fresh gate，覆盖跨模式隔离而不启动任何 Agent。
def test_offline_output_cannot_be_reused_for_live(tmp_path: Path) -> None:
    output_dir = tmp_path / "mixed"
    output_dir.mkdir()
    (output_dir / "offline_launch.json").write_text("{}\n", encoding="utf-8")

    with pytest.raises(RuntimeError, match="not fresh"):
        pilot._ensure_fresh_output(output_dir)

