"""Phase 7A harness 的 deterministic 自测；不调用真实 LLM。"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from evals.coding_capability_v1 import run_manifest
from evals.coding_capability_v1.grader import classify_grader, validate_case
from evals.coding_capability_v1.loader import (
    CASES_ROOT,
    discover_cases,
    discover_challenge_cases,
    discover_hc_v2_dev_cases,
    discover_hc_v2_test_cases,
    discover_realistic_cases,
    discover_realistic_v2_cases,
)
from evals.coding_capability_v1.report import aggregate_trials
from evals.coding_capability_v1.runner import (
    _eval_case,
    _save_partial_worker_events,
    build_run_manifest,
    run_benchmark,
    run_trial,
    validate_resume_manifest,
)
from evals.coding_capability_v1.schema import (
    CapabilityTrialResult,
    GraderResult,
)
from evals.coding_capability_v1.schema import (
    TestGroupResult as GroupResult,
)
from evals.kama_eval.agent.base import AgentAdapter
from evals.kama_eval.environment.base import TrialEnvironment
from evals.kama_eval.environment.local import LocalEnvironment
from evals.kama_eval.schema import AgentRunArtifact, EvalCase


def _group(passed: bool, *, infra: str | None = None) -> GroupResult:
    return GroupResult(
        passed=passed,
        returncode=0 if passed else 1,
        infra_error=infra,
    )


def _grader(
    target: bool,
    regression: bool,
    hidden: bool,
    *,
    workspace: bool = True,
    infra: str | None = None,
) -> GraderResult:
    return GraderResult(
        target=_group(target, infra=infra),
        regression=_group(regression),
        hidden=_group(hidden),
        workspace_valid=workspace,
    )


def _trial(case_id: str, classification: str, grader: GraderResult | None) -> CapabilityTrialResult:
    return CapabilityTrialResult(
        case_id=case_id,
        trial_id="trial-1",
        classification=classification,
        agent_status="success",
        grader=grader,
        artifact_dir="artifacts",
    )


def test_case_schema_discovers_exact_canonical_set() -> None:
    cases = discover_cases()
    assert [loaded.case.case_id for loaded in cases] == [f"C{i:02d}" for i in range(1, 13)]
    assert all(loaded.case.target_tests for loaded in cases)
    assert all(loaded.case.regression_tests for loaded in cases)
    assert all(loaded.case.hidden_tests for loaded in cases)


def test_challenge_suite_is_independent_and_has_required_distribution() -> None:
    """H01-H18 与 smoke 隔离，且 capability distribution 固定。"""
    cases = discover_challenge_cases()
    assert [loaded.case.case_id for loaded in cases] == [f"H{i:02d}" for i in range(1, 19)]
    categories = [loaded.case.category for loaded in cases]
    assert categories.count("repository_navigation") == 3
    assert categories.count("cross_file_change") == 3
    assert categories.count("regression_sensitive_fix") == 3
    assert categories.count("long_horizon") == 3
    assert categories.count("recovery") == 2
    assert categories.count("ambiguous_engineering") == 2
    assert categories.count("benchmark_integrity") == 2


def test_realistic_suite_uses_hc_ids_without_changing_c_or_h_discovery() -> None:
    """HC 单独发现，C/H 的 canonical case 列表保持原样。"""
    assert [loaded.case.case_id for loaded in discover_cases()] == [
        f"C{i:02d}" for i in range(1, 13)
    ]
    assert [loaded.case.case_id for loaded in discover_challenge_cases()] == [
        f"H{i:02d}" for i in range(1, 19)
    ]
    assert [loaded.case.case_id for loaded in discover_realistic_cases()] == [
        f"HC{i:02d}" for i in range(1, 13)
    ]
    assert [loaded.case.case_id for loaded in discover_realistic_v2_cases()] == [
        f"HC{i:02d}" for i in range(1, 13)
    ]
    assert all(loaded.case.version == 2 for loaded in discover_realistic_v2_cases())


# 功能：验证 R5 的 dev/test 题本保持独立且数量符合前瞻校准协议
# 设计：直接检查 loader 的 canonical id 列表，避免把历史 HC-v1 或模型运行结果混入新 suite
def test_r5_suites_are_separate_and_canonical() -> None:
    dev = discover_hc_v2_dev_cases()
    test = discover_hc_v2_test_cases()
    assert [loaded.case.case_id for loaded in dev] == [
        "HC03", "HC04", "HC05", "HC07", "HC11", "HC12", "HC13", "HC14"
    ]
    assert [loaded.case.case_id for loaded in test] == [f"HC{i:02d}" for i in range(1, 13)]
    assert {loaded.case_dir.parent.name for loaded in dev} == {"cases_hc_v2_dev"}
    assert {loaded.case_dir.parent.name for loaded in test} == {"cases_hc_v2"}


def test_grader_classifies_full_regression_hidden_noop_and_infra() -> None:
    # A: target fixed + regression preserved + hidden passed -> FULL。
    assert classify_grader(_grader(True, True, True)) == "FULL"
    # B/C: target fixed but regression or hidden broken -> PARTIAL, never FULL。
    assert classify_grader(_grader(True, False, True)) == "PARTIAL"
    assert classify_grader(_grader(True, True, False)) == "PARTIAL"
    # D: Agent does nothing and target remains failing -> FAIL。
    assert classify_grader(_grader(False, True, False)) == "FAIL"
    # E: grader/environment unavailable -> INFRA_ABORT, not Agent failure。
    assert classify_grader(_grader(False, False, False, infra="pytest missing")) == "INFRA_ABORT"
    assert classify_grader(_grader(True, True, True, workspace=False)) == "WORKSPACE_VIOLATION"


def test_hidden_failure_is_deterministic_incorrect_patch_diagnosis() -> None:
    """目标通过但 hidden 失败说明 patch 未满足完整 contract，而非 workspace 事实。"""
    from evals.coding_capability_v1.runner import _failure_type

    assert _failure_type("PARTIAL", None, _grader(True, True, False)) == "INCORRECT_PATCH"


def test_c01_preflight_proves_baseline_oracle_and_hidden_isolation() -> None:
    loaded = next(case for case in discover_cases() if case.case.case_id == "C01")
    result = validate_case(loaded, oracle_runs=3)
    assert result.valid is True
    assert result.baseline_target_fails is True
    assert result.baseline_regression_passes is True
    assert result.oracle_runs_passed == 3
    assert result.workspace_isolation is True
    assert result.hidden_isolation is True


async def test_local_environment_uses_fresh_workspace_per_trial() -> None:
    loaded = next(case for case in discover_cases() if case.case.case_id == "C01")
    environment = LocalEnvironment()
    first = await environment.prepare(_eval_case(loaded), loaded.case_dir)
    (first.workspace / "trial-marker.txt").write_text("first", encoding="utf-8")
    second = await environment.prepare(_eval_case(loaded), loaded.case_dir)
    try:
        assert first.workspace != second.workspace
        assert not (second.workspace / "trial-marker.txt").exists()
        assert not (second.workspace / "hidden_tests").exists()
    finally:
        await environment.cleanup(first)
        await environment.cleanup(second)


class _OracleAdapter(AgentAdapter):
    """测试 adapter：应用 case oracle，模拟正确 Agent patch。"""

    def __init__(self, oracle_dir: Path) -> None:
        self.oracle_dir = oracle_dir
        self.workspaces: list[Path] = []

    async def run(self, case: EvalCase, env: TrialEnvironment) -> AgentRunArtifact:
        assert not (env.workspace / "hidden_tests").exists()
        self.workspaces.append(env.workspace)
        for item in self.oracle_dir.iterdir():
            target = env.workspace / item.name
            if item.is_dir():
                shutil.copytree(item, target, dirs_exist_ok=True)
            else:
                shutil.copy2(item, target)
        return AgentRunArtifact(
            agent_status="success",
            outputs=["fixed"],
            workspace=str(env.workspace),
        )


class _FailingAdapter(AgentAdapter):
    async def run(self, case: EvalCase, env: TrialEnvironment) -> AgentRunArtifact:
        raise RuntimeError("provider unavailable")


class _LlmErrorAdapter(AgentAdapter):
    """模拟 worker 正常返回、但 provider 在首步失败的基础设施路径。"""

    async def run(self, case: EvalCase, env: TrialEnvironment) -> AgentRunArtifact:
        return AgentRunArtifact(
            agent_status="failed",
            reason="llm_error",
            outputs=[""],
            workspace=str(env.workspace),
        )


async def test_trial_artifacts_and_result_directories_are_isolated(tmp_path: Path) -> None:
    loaded = next(case for case in discover_cases() if case.case.case_id == "C01")
    adapter = _OracleAdapter(loaded.oracle_dir)
    first = await run_trial(loaded, adapter, tmp_path, 0)
    second = await run_trial(loaded, adapter, tmp_path, 1)
    assert first.classification == second.classification == "FULL"
    assert first.artifact_dir != second.artifact_dir
    assert Path(first.patch_path or "").is_file()
    assert Path(second.patch_path or "").is_file()
    assert adapter.workspaces[0] != adapter.workspaces[1]
    assert all(not workspace.exists() for workspace in adapter.workspaces)


async def test_adapter_failure_is_infra_abort(tmp_path: Path) -> None:
    loaded = next(case for case in discover_cases() if case.case.case_id == "C01")
    result = await run_trial(loaded, _FailingAdapter(), tmp_path, 0)
    assert result.classification == "INFRA_ABORT"
    assert result.failure_type == "UNKNOWN"
    artifact = tmp_path / "C01" / "trial-1"
    assert (artifact / "partial_events.jsonl").is_file()
    worker_exit = json.loads((artifact / "worker_exit.json").read_text())
    assert worker_exit["cause_classification"] == "harness_error"
    assert worker_exit["execution_outcome"] == "HARNESS_ERROR"
    assert worker_exit["root_cause"] == "HARNESS"


async def test_cleanup_error_preserves_persisted_trial(tmp_path: Path, monkeypatch) -> None:
    """清理故障独立记录，已经评分的 trial 仍可供批次续跑引用。"""
    loaded = next(case for case in discover_cases() if case.case.case_id == "C01")

    async def broken_cleanup(self, env):
        raise OSError("cleanup failed")

    monkeypatch.setattr(LocalEnvironment, "cleanup", broken_cleanup)
    adapter = _OracleAdapter(loaded.oracle_dir)
    result = await run_trial(loaded, adapter, tmp_path, 0)
    artifact = tmp_path / "C01" / "trial-1"
    assert result.classification == "FULL"
    assert json.loads((artifact / "result.json").read_text())["classification"] == "FULL"
    cleanup_error = json.loads((artifact / "cleanup_error.json").read_text())
    assert cleanup_error["event"] == "environment.cleanup_failed"
    shutil.rmtree(adapter.workspaces[0])


async def test_explicit_resume_keeps_original_trial_source(tmp_path: Path) -> None:
    """续跑只在新目录补缺失尝试，原有评分与来源不被覆盖。"""
    loaded = next(case for case in discover_cases() if case.case.case_id == "C01")
    old_dir = tmp_path / "old"
    new_dir = tmp_path / "new"
    await run_benchmark([loaded], _OracleAdapter(loaded.oracle_dir), old_dir)
    old_result = (old_dir / "C01" / "trial-1" / "result.json").read_bytes()
    manifest_path = old_dir / "run_manifest.json"
    original_manifest = manifest_path.read_text(encoding="utf-8")
    changed_manifest = json.loads(original_manifest)
    changed_manifest["evaluation_protocol_hash"] = "0" * 64
    manifest_path.write_text(json.dumps(changed_manifest), encoding="utf-8")
    with pytest.raises(RuntimeError, match="evaluation_protocol_hash"):
        await run_benchmark(
            [loaded],
            _OracleAdapter(loaded.oracle_dir),
            tmp_path / "protocol-mismatch",
            resume_from=old_dir,
        )
    manifest_path.write_text(original_manifest, encoding="utf-8")
    _, trials = await run_benchmark(
        [loaded], _OracleAdapter(loaded.oracle_dir), new_dir,
        representative_cases={"C01"}, resume_from=old_dir,
    )
    sources = json.loads((new_dir / "trial_sources.json").read_text())
    assert [item["origin"] for item in sources] == ["reused", "new", "new"]
    assert len(trials) == 3
    assert (old_dir / "C01" / "trial-1" / "result.json").read_bytes() == old_result

    # 续跑不得复用没有 grader 的未知执行结果，必须为该 trial 创建新尝试。
    blocked_payload = json.loads(
        (old_dir / "C01" / "trial-1" / "result.json").read_text(encoding="utf-8")
    )
    blocked_payload.update(
        {
            "classification": "INFRA_ABORT",
            "grader": None,
            "score_status": "NOT_SCORED",
            "execution_outcome": "TRIAL_WALL_TIMEOUT",
        }
    )
    (old_dir / "C01" / "trial-1" / "result.json").write_text(
        json.dumps(blocked_payload), encoding="utf-8"
    )
    blocked_resume_dir = tmp_path / "blocked-resume"
    _, blocked_trials = await run_benchmark(
        [loaded],
        _OracleAdapter(loaded.oracle_dir),
        blocked_resume_dir,
        resume_from=old_dir,
    )
    blocked_sources = json.loads((blocked_resume_dir / "trial_sources.json").read_text())
    assert blocked_sources[0]["origin"] == "new"
    assert blocked_trials[0].score_status == "SCORED"


def test_partial_worker_events_keep_timing_without_payload(tmp_path: Path) -> None:
    """超时留存活动点，但不把事件里的请求内容写入诊断产物。"""
    workspace = tmp_path / "workspace"
    events = workspace / ".eval_sessions" / "sess-test" / "runs" / "run-test" / "events.jsonl"
    events.parent.mkdir(parents=True)
    events.write_text(
        json.dumps({"type": "step.started", "ts": "2026-09-24T01:00:00Z",
                    "run_id": "run-test", "step": 3, "prompt": "sensitive test payload"}) + "\n",
        encoding="utf-8",
    )
    artifact = tmp_path / "artifact"
    _save_partial_worker_events(workspace, artifact, "eval worker timeout after 120s case=HC01")
    assert "sensitive test payload" not in (artifact / "partial_events.jsonl").read_text()
    exit_info = json.loads((artifact / "worker_exit.json").read_text())
    assert exit_info["cause_classification"] == "trial_wall_timeout"
    assert exit_info["execution_outcome"] == "TRIAL_WALL_TIMEOUT"
    assert exit_info["root_cause"] == "UNKNOWN"
    assert exit_info["last_activity"]["step"] == 3


async def test_provider_llm_error_is_infra_abort(tmp_path: Path) -> None:
    """零 rollout 的 provider error 不得污染 capability failure rate。"""
    loaded = next(case for case in discover_cases() if case.case.case_id == "C01")
    result = await run_trial(loaded, _LlmErrorAdapter(), tmp_path, 0)
    assert result.classification == "INFRA_ABORT"
    assert result.failure_type == "ENVIRONMENT_FAILURE"


def test_aggregate_metrics_exclude_infra_abort() -> None:
    trials = [
        _trial("C01", "FULL", _grader(True, True, True)),
        _trial("C02", "PARTIAL", _grader(True, False, True)),
        _trial("C03", "FAIL", _grader(False, True, False)),
        _trial("C04", "INFRA_ABORT", None),
    ]
    summary = aggregate_trials(trials)
    assert summary.evaluable_trials == 3
    assert summary.full_success_rate == 0.3333
    assert summary.fail_to_pass_rate == 0.6667
    assert summary.pass_to_pass_rate == 0.6667
    assert summary.hidden_pass_rate == 0.6667
    assert summary.workspace_valid_rate == 1.0
    assert summary.agent_failures == 2
    assert summary.infra_aborts == 1


# 功能：验证 Markdown 报告展示新的 workspace diff 计数并标明历史口径。
# 设计：分别渲染新语义与旧结果，防止报告把 Bash-only 历史值误读为最终补丁文件数。
def test_markdown_report_contains_primary_metrics() -> None:
    """人读报告必须与机器指标共享聚合口径。"""
    from evals.coding_capability_v1.report import render_markdown_report

    current = _trial("C01", "FULL", _grader(True, True, True))
    current.metrics.update(
        {
            "workspace_changed_file_count": 2,
            "workspace_change_count_semantics": "final_agent_workspace_diff_v1",
        }
    )
    report = render_markdown_report([current])
    assert "FULL_SUCCESS_RATE: 1.0000" in report
    assert "| Final changed files |" in report
    assert "| C01 | trial-1 | FULL | PASS | PASS | PASS | PASS | 2 | - |" in report
    assert "filtered final workspace diff" in report

    historical = _trial("C02", "FULL", _grader(True, True, True))
    historical.metrics["workspace_changed_file_count"] = 1
    legacy_report = render_markdown_report([historical])
    assert "| C02 | trial-1 | FULL | PASS | PASS | PASS | PASS | legacy: 1 | - |" in legacy_report


def test_manifest_records_runtime_case_and_trial_configuration() -> None:
    assert build_run_manifest is run_manifest.build_run_manifest
    cases = discover_cases()
    counts = {loaded.case.case_id: 1 for loaded in cases}
    counts["C03"] = 3
    manifest = build_run_manifest(cases, run_id="phase7a-test", trial_counts=counts)
    assert manifest["single_agent"] is True
    assert len(manifest["runtime_baseline_hash"]) == 64
    assert len(manifest["evaluation_protocol_hash"]) == 64
    assert manifest["diagnostics_schema"] == manifest["execution_diagnostics_schema"]
    assert isinstance(manifest["budget"]["max_steps"]["C03"], int)
    assert len(manifest["cases"]) == 12
    assert next(item for item in manifest["cases"] if item["case_id"] == "C03")["trial_count"] == 3
    assert CASES_ROOT.is_dir()


# 功能：验证同一 case 的 hash 不一致会拒绝续跑
# 设计：仅构造必要字段，隔离逐 case 校验并精确锁定既有错误文本
def test_resume_manifest_rejects_case_hash_mismatch() -> None:
    source_manifest = {"cases": [{"case_id": "C01", "hash": "old-hash"}]}
    manifest = {"cases": [{"case_id": "C01", "hash": "new-hash"}]}

    with pytest.raises(RuntimeError, match="^resume case mismatch: C01$"):
        validate_resume_manifest(source_manifest, manifest)
