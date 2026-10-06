"""验证 HC-v2 预算控制器按实际结果与缓存用量停止后续 trial。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
import scripts.run_hc_v2_budgeted as budgeted
from evals.coding_capability_v1.loader import discover_hc_v2_test_cases
from scripts.run_hc_v2_budgeted import (
    read_trial_usage,
    run_budgeted_batch,
)

FREEZE_PATH = (
    Path(__file__).resolve().parents[2]
    / "evals/coding_capability_v1/hc_v2_test_protocol_v2_freeze_manifest.json"
)
R5_FREEZE_PATH = FREEZE_PATH.with_name("hc_v2_test_freeze_manifest.json")


# 读取冻结 manifest 作为单测替身，不执行依赖当前 runtime 哈希的生产核验。
def _offline_protocol_v2_identity() -> dict[str, Any]:
    freeze = json.loads(FREEZE_PATH.read_text(encoding="utf-8"))
    return {
        "freeze": freeze,
        "cases": discover_hc_v2_test_cases(),
        "runtime_baseline_hash": freeze["runtime_baseline_hash"],
        "evaluation_protocol_hash": freeze["evaluation_protocol_hash"],
        "suite_hash": freeze["suite_hash"],
    }


# 功能：让批次控制测试使用稳定的冻结身份替身。
# 设计：只读取 manifest 与题本，不执行当前 runtime 哈希核验或启动 Provider。
@pytest.fixture(autouse=True)
def _use_static_identity_for_offline_batch_tests(monkeypatch: pytest.MonkeyPatch) -> None:
    identity = _offline_protocol_v2_identity()
    monkeypatch.setattr(
        budgeted,
        "verify_frozen_identity",
        lambda *_args, **_kwargs: identity,
    )


# 功能：验证独立 protocol v2 freeze 保持题本身份并固定本轮额度与试点。
# 设计：同时重算当前 identity 并读取旧 R5 freeze，确保新协议只分叉执行规则而未更换题本。
def test_protocol_v2_freeze_binds_cases_environment_and_caps() -> None:
    identity = budgeted.verify_frozen_identity()
    old = json.loads(R5_FREEZE_PATH.read_text(encoding="utf-8"))
    new = identity["freeze"]

    assert new["protocol_version"] == "HC-v2-test-protocol-v2"
    assert new["suite_hash"] == old["suite_hash"]
    assert {
        item["case_id"]: item["case_hash"] for item in new["cases"]
    } == {item["case_id"]: item["case_hash"] for item in old["cases"]}
    assert new["evaluation_protocol_hash"] != old["evaluation_protocol_hash"]
    assert new["pilot_policy"]["case_ids"] == ["HC01", "HC06", "HC10"]
    assert new["pilot_policy"]["max_model_responses_per_trial"] == 39
    assert new["pilot_policy"]["max_tokens_per_trial_including_cache"] == 1_200_000
    assert new["pilot_policy"]["max_batch_tokens_including_cache"] == 3_600_000
    assert new["pilot_policy"]["case_wall_timeouts_seconds"] == {
        "HC01": 120,
        "HC06": 240,
        "HC10": 120,
    }
    assert new["model"]["default_model"]
    assert new["tool_whitelist"]
    assert new["environment"]["dependency_lock_sha256"]


# 模拟 CLI 单题输出目录，包含与真实 harness 一致的来源、结果和 usage 事件。
def _fake_cli(
    case_id: str,
    output_dir: Path,
    resume_from: Path | None,
    *,
    usage: dict[str, int],
    score_status: str = "SCORED",
) -> int:
    del resume_from
    trial_dir = output_dir / case_id / "trial-1"
    events_dir = trial_dir / "runs" / "offline-run"
    events_dir.mkdir(parents=True)
    (trial_dir / "trial_manifest.json").write_text("{}", encoding="utf-8")
    event = {
        "type": "llm.usage",
        "input_tokens": usage["input_tokens"],
        "output_tokens": usage["output_tokens"],
        "cache_read_input_tokens": usage["cache_read_tokens"],
        "cache_creation_input_tokens": usage["cache_creation_tokens"],
    }
    (events_dir / "events.jsonl").write_text(json.dumps(event) + "\n", encoding="utf-8")
    result_path = trial_dir / "result.json"
    result_path.write_text(
        json.dumps(
            {
                "case_id": case_id,
                "trial_id": "trial-1",
                "classification": "FULL" if score_status == "SCORED" else "INFRA_ABORT",
                "score_status": score_status,
                "execution_outcome": "COMPLETED" if score_status == "SCORED" else "PROVIDER_ERROR",
                "metrics": usage,
            }
        ),
        encoding="utf-8",
    )
    (output_dir / "trial_sources.json").write_text(
        json.dumps(
            [
                {
                    "case_id": case_id,
                    "trial_id": "trial-1",
                    "origin": "new",
                    "result_path": str(result_path.resolve()),
                }
            ]
        ),
        encoding="utf-8",
    )
    return 0 if score_status == "SCORED" else 2


# 功能：验证累计 token 达到上限后保存分项 usage、记录越额并阻止第二题启动
# 设计：离线 CLI 替身写入真实格式的 llm.usage 事件，令 cache_read 和 cache_creation 共同触发额度门槛
def test_budgeted_runner_stops_after_token_cap_and_saves_reason(tmp_path: Path) -> None:
    usage = {
        "input_tokens": 4,
        "output_tokens": 3,
        "cache_read_tokens": 2,
        "cache_creation_tokens": 1,
    }

    # 通过固定低用量响应验证停止原因来自 trial 数而非 token 门槛。
    def run_fake(case_id: str, output_dir: Path, resume_from: Path | None) -> int:
        return _fake_cli(case_id, output_dir, resume_from, usage=usage)

    report = run_budgeted_batch(
        output_dir=tmp_path / "budgeted",
        max_trials=3,
        max_tokens=8,
        command_runner=run_fake,
    )

    assert report["launched_trial_count"] == 1
    assert len(report["trials"]) == 1
    assert report["stop_reason"] == "TOKEN_CAP_REACHED_AFTER_TRIAL"
    assert report["usage"] == {
        "input_tokens": 4,
        "output_tokens": 3,
        "cache_read_tokens": 2,
        "cache_creation_tokens": 1,
        "provider_response_count": 1,
        "total_tokens_including_cache": 10,
        "token_usage_complete": True,
    }
    assert report["token_cap_overshoot"] == 2
    saved = json.loads(
        (tmp_path / "budgeted" / "budgeted_batch_manifest.json").read_text(encoding="utf-8")
    )
    assert saved["status"] == "STOPPED"
    assert "in-flight response may exceed" in saved["token_cap_note"]


# 功能：验证本批 trial 数上限阻止启动超过指定数量的真实题目
# 设计：每题模拟为已评分且低 token 用量，确认停止来自 trial cap 而非 token 或评分门槛
def test_budgeted_runner_enforces_trial_cap(tmp_path: Path) -> None:
    usage = {
        "input_tokens": 1,
        "output_tokens": 1,
        "cache_read_tokens": 0,
        "cache_creation_tokens": 0,
    }
    started: list[str] = []

    def run_fake(case_id: str, output_dir: Path, resume_from: Path | None) -> int:
        started.append(case_id)
        return _fake_cli(case_id, output_dir, resume_from, usage=usage)

    report = run_budgeted_batch(
        output_dir=tmp_path / "trial-capped",
        max_trials=1,
        max_tokens=10_000,
        command_runner=run_fake,
    )

    assert started == ["HC01"]
    assert report["launched_trial_count"] == 1
    assert report["stop_reason"] == "TRIAL_CAP_REACHED"


# 功能：验证首个试点题未评分时批次立即停止并保留其执行结果
# 设计：模拟 Provider 故障产生 NOT_SCORED 结果，确保控制器不继续消耗后续正式题目的 API 额度
def test_budgeted_runner_stops_on_unscored_pilot(tmp_path: Path) -> None:
    usage = {
        "input_tokens": 0,
        "output_tokens": 0,
        "cache_read_tokens": 0,
        "cache_creation_tokens": 0,
    }

    # 通过 Provider 故障结果验证未评分试点不会触发后续模型调用。
    def run_fake(case_id: str, output_dir: Path, resume_from: Path | None) -> int:
        return _fake_cli(case_id, output_dir, resume_from, usage=usage, score_status="NOT_SCORED")

    report = run_budgeted_batch(
        output_dir=tmp_path / "unscored",
        max_trials=3,
        max_tokens=10_000,
        command_runner=run_fake,
    )

    assert report["launched_trial_count"] == 1
    assert report["not_scored_trial_count"] == 1
    assert report["stop_reason"] == "UNSCORED_TRIAL"
    assert report["trials"][0]["case_id"] == "HC01"
    assert report["usage"]["token_usage_complete"] is False
    assert report["token_cap_overshoot"] is None
    assert report["token_cap_overshoot_status"] == "UNKNOWN_INCOMPLETE_TOKEN_USAGE"


# 功能：验证 timeout 的脱敏 partial_events 保留 Provider response 数并标注 token 不完整
# 设计：只写入安全事件类型而不提供 usage 数值，确认报告不会把缺失值解释成零消耗
def test_partial_timeout_events_report_unknown_token_usage(tmp_path: Path) -> None:
    trial_dir = tmp_path / "HC11" / "trial-1"
    trial_dir.mkdir(parents=True)
    result_path = trial_dir / "result.json"
    result_path.write_text(
        json.dumps({"score_status": "NOT_SCORED", "metrics": {}}),
        encoding="utf-8",
    )
    (trial_dir / "partial_events.jsonl").write_text(
        "\n".join(
            json.dumps({"record_type": "activity", "event": "llm.usage"})
            for _ in range(2)
        )
        + "\n",
        encoding="utf-8",
    )

    usage = read_trial_usage(result_path)

    assert usage.llm_usage_events == 2
    assert usage.total_tokens == 0
    assert usage.token_usage_complete is False


# 功能：验证 --resume-from 复用已评分 trial 不计为本批新启动的 API trial
# 设计：提供冻结身份匹配的离线来源批次，并用新题替身确认额度只统计本批真正启动的 trial
def test_budgeted_runner_reuses_scored_trial_without_charging_batch(tmp_path: Path) -> None:
    source_root = tmp_path / "source"
    source_trial = source_root / "HC01" / "HC01" / "trial-1"
    source_trial.mkdir(parents=True)
    source_result = source_trial / "result.json"
    source_result.write_text(
        json.dumps(
            {
                "case_id": "HC01",
                "trial_id": "trial-1",
                "classification": "FULL",
                "score_status": "SCORED",
                "execution_outcome": "COMPLETED",
                "metrics": {"input_tokens": 1, "output_tokens": 1},
            }
        ),
        encoding="utf-8",
    )
    (source_trial / "trial_manifest.json").write_text("{}", encoding="utf-8")
    (source_root / "HC01" / "run_manifest.json").write_text("{}", encoding="utf-8")
    identity = budgeted.verify_frozen_identity()
    (source_root / "budgeted_batch_manifest.json").write_text(
        json.dumps(
            {
                "evaluation_mode": "REAL_MODEL_FROZEN_CAPABILITY",
                "capability_score_eligible": True,
                "runtime_baseline_hash": identity["runtime_baseline_hash"],
                "evaluation_protocol_hash": identity["evaluation_protocol_hash"],
                "suite_hash": identity["suite_hash"],
            }
        ),
        encoding="utf-8",
    )
    usage = {
        "input_tokens": 1,
        "output_tokens": 1,
        "cache_read_tokens": 0,
        "cache_creation_tokens": 0,
    }
    new_cases: list[str] = []

    # 将冻结来源中的已评分题标记为复用，其余题走新的离线 CLI 替身。
    def run_fake(case_id: str, output_dir: Path, resume_case: Path | None) -> int:
        if resume_case is not None:
            reused_result = resume_case / case_id / "trial-1" / "result.json"
            if reused_result.is_file():
                output_dir.mkdir(parents=True)
                (output_dir / "trial_sources.json").write_text(
                    json.dumps(
                        [
                            {
                                "case_id": case_id,
                                "trial_id": "trial-1",
                                "origin": "reused",
                                "result_path": str(reused_result.resolve()),
                            }
                        ]
                    ),
                    encoding="utf-8",
                )
                return 0
        new_cases.append(case_id)
        return _fake_cli(case_id, output_dir, None, usage=usage)

    report = run_budgeted_batch(
        output_dir=tmp_path / "resumed",
        max_trials=1,
        max_tokens=100,
        resume_from=source_root,
        command_runner=run_fake,
    )

    assert new_cases == ["HC06"]
    assert report["launched_trial_count"] == 1
    assert report["trials"][0]["case_id"] == "HC01"
    assert report["trials"][0]["origin"] == "reused"
    assert report["trials"][0]["trial_launched"] is False


# 功能：验证 resume 来源的 protocol hash 不匹配时在启动新题前拒绝续跑。
# 设计：构造其余字段均合法、仅 protocol hash 不同的来源 manifest，隔离确认身份门禁。
def test_budgeted_runner_rejects_resume_protocol_hash_mismatch(tmp_path: Path) -> None:
    identity = budgeted.verify_frozen_identity()
    source_root = tmp_path / "old-protocol"
    source_root.mkdir()
    (source_root / "budgeted_batch_manifest.json").write_text(
        json.dumps(
            {
                "evaluation_mode": "REAL_MODEL_FROZEN_CAPABILITY",
                "capability_score_eligible": True,
                "runtime_baseline_hash": identity["runtime_baseline_hash"],
                "evaluation_protocol_hash": "old-protocol-hash",
                "suite_hash": identity["suite_hash"],
            }
        ),
        encoding="utf-8",
    )

    with pytest.raises(RuntimeError, match="resume source identity"):
        run_budgeted_batch(
            output_dir=tmp_path / "must-not-start",
            max_trials=1,
            resume_from=source_root,
            command_runner=lambda *_args: pytest.fail("hash mismatch must stop before trial"),
        )


# 功能：验证 SCORED 结果只要 token 用量不完整就立即停止后续 pilot。
# 设计：离线结果保留部分可计数的 input/output，但缺少 cache 字段，确保缺值不会按零放行。
def test_budgeted_runner_stops_when_scored_trial_usage_is_incomplete(tmp_path: Path) -> None:
    def run_missing_cache(case_id: str, output_dir: Path, resume_from: Path | None) -> int:
        del resume_from
        trial_dir = output_dir / case_id / "trial-1"
        event_dir = trial_dir / "runs" / "offline-run"
        event_dir.mkdir(parents=True)
        (trial_dir / "trial_manifest.json").write_text("{}", encoding="utf-8")
        (event_dir / "events.jsonl").write_text(
            json.dumps(
                {"type": "llm.usage", "input_tokens": 5, "output_tokens": 2}
            )
            + "\n",
            encoding="utf-8",
        )
        result_path = trial_dir / "result.json"
        result_path.write_text(
            json.dumps(
                {
                    "case_id": case_id,
                    "trial_id": "trial-1",
                    "classification": "FULL",
                    "score_status": "SCORED",
                    "execution_outcome": "COMPLETED",
                    "metrics": {"input_tokens": 5, "output_tokens": 2},
                }
            ),
            encoding="utf-8",
        )
        (output_dir / "trial_sources.json").write_text(
            json.dumps(
                [
                    {
                        "case_id": case_id,
                        "trial_id": "trial-1",
                        "origin": "new",
                        "result_path": str(result_path.resolve()),
                    }
                ]
            ),
            encoding="utf-8",
        )
        return 0

    report = run_budgeted_batch(
        output_dir=tmp_path / "missing-usage",
        max_trials=3,
        command_runner=run_missing_cache,
    )

    assert report["launched_trial_count"] == 1
    assert report["stop_reason"] == "TOKEN_USAGE_UNAVAILABLE"
    assert report["usage"]["token_usage_complete"] is False


# 功能：验证默认预算在三个 pilot 全部评分后停止，不自动扩展到其余九题。
# 设计：离线替身让每题都成功且用量极低，确保唯一停止条件是三次默认启动上限。
def test_default_batch_limit_starts_only_three_scored_pilots(tmp_path: Path) -> None:
    usage = {
        "input_tokens": 1,
        "output_tokens": 1,
        "cache_read_tokens": 0,
        "cache_creation_tokens": 0,
    }
    started: list[str] = []

    # 记录被预算循环启动的题目，同时写入成功 trial 的离线事件。
    def run_fake(case_id: str, output_dir: Path, resume_from: Path | None) -> int:
        started.append(case_id)
        return _fake_cli(case_id, output_dir, resume_from, usage=usage)

    report = run_budgeted_batch(
        output_dir=tmp_path / "default-three",
        max_tokens=10_000,
        command_runner=run_fake,
    )

    assert started == ["HC01", "HC06", "HC10"]
    assert len(set(started)) == 3
    assert report["launched_trial_count"] == 3
    assert report["default_trial_cap"] == 3
    assert report["max_trial_launches"] == 3
    assert report["trial_cap_explicitly_expanded"] is False
    assert report["pilot_gate"] == "PASS_ALL_SCORED"
    assert report["stop_reason"] == "TRIAL_CAP_REACHED"


# 功能：验证新协议拒绝将有限 pilot 扩展到三个 trial 以上。
# 设计：在 CLI 替身前传入越界值，确保无效额度不创建题目输出或启动 API。
def test_trial_cap_rejects_values_above_three(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="between 1 and 3"):
        run_budgeted_batch(
            output_dir=tmp_path / "too-many",
            max_trials=4,
            command_runner=lambda *_args: pytest.fail("不应启动 trial"),
        )


# 功能：验证 timeout 汇总保留已完成响应数值，并将未完成响应标为未知。
# 设计：归档含活动 provider 阶段的脱敏事件，再由正式读取器核对分项合计和 completeness。
def test_timeout_archive_preserves_completed_numeric_usage(tmp_path: Path) -> None:
    from evals.kama_eval.execution_diagnostics import archive_workspace_diagnostics

    workspace = tmp_path / "workspace"
    control_dir = tmp_path / "control"
    diagnostic_path = control_dir / ".eval_execution_diagnostics.jsonl"
    diagnostic_path.parent.mkdir(parents=True)
    records = [
        {
            "schema_version": 2,
            "record_type": "phase.started",
            "phase": "provider",
            "phase_id": "provider:run-1:2",
            "outcome": "IN_FLIGHT",
            "run_id": "run-1",
            "step": 2,
        },
        {
            "schema_version": 2,
            "record_type": "activity",
            "phase": "provider",
            "event": "llm.usage",
            "run_id": "run-1",
            "input_tokens": 11,
            "output_tokens": 7,
            "cache_read_tokens": 5,
            "cache_creation_tokens": 3,
            "token_usage_complete": True,
        },
    ]
    diagnostic_path.write_text(
        "\n".join(json.dumps(record) for record in records) + "\n", encoding="utf-8"
    )
    trial_dir = tmp_path / "HC11" / "trial-1"
    archive_workspace_diagnostics(
        workspace,
        trial_dir,
        RuntimeError("eval worker timeout after 150s case=HC11"),
        control_dir=control_dir,
    )
    result_path = trial_dir / "result.json"
    result_path.write_text(
        json.dumps({"score_status": "NOT_SCORED", "metrics": {}}), encoding="utf-8"
    )

    usage = read_trial_usage(result_path)
    archived = json.loads((trial_dir / "token_usage.json").read_text(encoding="utf-8"))
    partial = (trial_dir / "partial_events.jsonl").read_text(encoding="utf-8")

    assert usage.input_tokens == 11
    assert usage.output_tokens == 7
    assert usage.cache_read_tokens == 5
    assert usage.cache_creation_tokens == 3
    assert usage.llm_usage_events == 1
    assert usage.token_usage_complete is False
    assert archived["schema_version"] == 2
    assert archived["pending_provider_response"] is True
    assert archived["token_usage_complete"] is False
    assert '"input_tokens": 11' in partial


# 功能：验证成功 run event 缺失字段或损坏行不会被静默当成零用量。
# 设计：保留一条有效 usage 并混入坏 JSON 与缺失 cache 字段，要求保留已知数且总量标未知。
def test_damaged_usage_events_keep_known_values_and_mark_unknown(tmp_path: Path) -> None:
    trial_dir = tmp_path / "damaged" / "trial-1"
    event_dir = trial_dir / "runs" / "run-1"
    event_dir.mkdir(parents=True)
    event_path = event_dir / "events.jsonl"
    event_path.write_text(
        "not-json\n"
        + json.dumps(
            {
                "type": "llm.usage",
                "input_tokens": 4,
                "output_tokens": 2,
                "cache_read_input_tokens": 1,
            }
        )
        + "\n",
        encoding="utf-8",
    )
    result_path = trial_dir / "result.json"
    result_path.write_text(
        json.dumps({"score_status": "SCORED", "metrics": {}}), encoding="utf-8"
    )

    usage = read_trial_usage(result_path)

    assert usage.input_tokens == 4
    assert usage.output_tokens == 2
    assert usage.cache_read_tokens == 1
    assert usage.cache_creation_tokens == 0
    assert usage.llm_usage_events == 1
    assert usage.token_usage_complete is False


# 功能：验证用量文件全缺失或损坏时返回未知状态而不是完整的零消耗。
# 设计：分别覆盖没有任何用量来源与损坏 token_usage.json 的 timeout trial，并断言不会误报完整。
@pytest.mark.parametrize("damage", ["missing", "corrupt"])
def test_missing_or_corrupt_usage_file_is_unknown(tmp_path: Path, damage: str) -> None:
    trial_dir = tmp_path / damage / "trial-1"
    trial_dir.mkdir(parents=True)
    result_path = trial_dir / "result.json"
    result_path.write_text(
        json.dumps({"score_status": "NOT_SCORED", "metrics": {}}), encoding="utf-8"
    )
    if damage == "corrupt":
        (trial_dir / "token_usage.json").write_text("{broken", encoding="utf-8")

    usage = read_trial_usage(result_path)

    assert usage.total_tokens == 0
    assert usage.token_usage_complete is False


# 功能：验证旧 v2 freeze 因 runtime 哈希落后而拒绝当前代码。
# 设计：先比较只读哈希，再撤销单测替身调用生产核验器，不触发 CLI 或 Provider。
def test_old_v2_freeze_rejects_current_runtime(monkeypatch: pytest.MonkeyPatch) -> None:
    from evals.coding_capability_v1.provenance import (
        evaluation_protocol_files,
        evaluation_protocol_hash,
        runtime_baseline_hash,
    )

    root = Path(__file__).resolve().parents[2]
    freeze = json.loads(FREEZE_PATH.read_text(encoding="utf-8"))
    protocol_paths = {path.resolve() for path in evaluation_protocol_files(root)}

    assert (root / "evals/kama_eval/execution_diagnostics.py").resolve() in protocol_paths
    assert (root / "scripts/run_hc_v2_budgeted.py").resolve() not in protocol_paths
    assert runtime_baseline_hash(root) != freeze["runtime_baseline_hash"]
    assert evaluation_protocol_hash(root) != freeze["evaluation_protocol_hash"]
    monkeypatch.undo()
    with pytest.raises(RuntimeError, match="runtime_baseline_hash differs from the R5 freeze"):
        budgeted.verify_frozen_identity(FREEZE_PATH)
