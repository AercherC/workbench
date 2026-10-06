"""验证 HC-v3 固定题目计划的身份、额度与安全续跑边界。"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import pytest
from evals.coding_capability_v1.loader import discover_hc_v2_test_cases
from scripts import run_hc_v3_budgeted as budgeted


# 读取冻结文件构造只用于离线批次测试的身份替身。
def _offline_batch_identity() -> dict[str, Any]:
    plan_path = budgeted.BATCH_PLAN_PATH
    parent_path = budgeted.PARENT_FREEZE_PATH
    plan = json.loads(plan_path.read_text(encoding="utf-8"))
    freeze = json.loads(parent_path.read_text(encoding="utf-8"))
    cases_by_id = {case.case.case_id: case for case in discover_hc_v2_test_cases()}
    return {
        "freeze": freeze,
        "cases": list(cases_by_id.values()),
        "runtime_baseline_hash": freeze["runtime_baseline_hash"],
        "evaluation_protocol_hash": freeze["evaluation_protocol_hash"],
        "suite_hash": freeze["suite_hash"],
        "plan": plan,
        "plan_hash": hashlib.sha256(plan_path.read_bytes()).hexdigest(),
        "parent_freeze_hash": hashlib.sha256(parent_path.read_bytes()).hexdigest(),
        "runner_hash": hashlib.sha256(Path(budgeted.__file__).read_bytes()).hexdigest(),
        "cases_by_id": cases_by_id,
    }


# 功能：让批次控制测试使用稳定的静态身份替身。
# 设计：静态读取冻结计划和题本，避免 setup 阶段依赖当前 runtime 哈希。
@pytest.fixture(autouse=True)
def _use_static_identity_for_offline_batch_tests(monkeypatch: pytest.MonkeyPatch) -> None:
    identity = _offline_batch_identity()
    monkeypatch.setattr(budgeted, "verify_batch_identity", lambda: identity)


# 生成符合 harness 格式的离线 trial 输出，不创建 Agent 或 Provider。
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
    (events_dir / "events.jsonl").write_text(
        json.dumps(
            {
                "type": "llm.usage",
                "input_tokens": usage["input_tokens"],
                "output_tokens": usage["output_tokens"],
                "cache_read_input_tokens": usage["cache_read_tokens"],
                "cache_creation_input_tokens": usage["cache_creation_tokens"],
            }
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


# 提供离线预算用量样本，并为四类 token 项设置明确数值。
def _usage(input_tokens: int = 1, output_tokens: int = 1) -> dict[str, int]:
    return {
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "cache_read_tokens": 1,
        "cache_creation_tokens": 1,
    }


# 功能：验证 scorer identity 与 case selection 分开冻结且只选择 HC02。
# 设计：读取正式 parent freeze 和 v3 plan 并重算 hash，确认题目选择没有改写评分身份。
def test_v3_plan_separates_scoring_identity_from_fixed_selection() -> None:
    identity = budgeted.verify_batch_identity()
    plan = identity["plan"]

    assert plan["protocol_version"] == "HC-v2-test-protocol-v3"
    assert plan["scoring_protocol"]["parent_protocol_version"] == "HC-v2-test-protocol-v2"
    assert plan["scoring_protocol"]["evaluation_protocol_hash"] == identity[
        "evaluation_protocol_hash"
    ]
    assert plan["batch_selection"]["case_ids"] == ["HC02"]
    assert [item["primary_capability"] for item in plan["batch_selection"]["cases"]] == ["D"]
    assert plan["budget_policy"]["max_trial_launches"] == 1
    assert plan["budget_policy"]["max_model_responses_per_trial"] == 39
    assert plan["budget_policy"]["max_tokens_per_trial_including_cache"] == 400_000
    assert plan["budget_policy"]["max_batch_tokens_including_cache"] == 400_000


# 功能：验证 v3 生产身份核验会拒绝 runtime 哈希已过期的父 freeze。
# 设计：撤销离线替身后只调用只读验证函数，不运行 trial、CLI 或 Provider。
def test_v3_identity_rejects_stale_parent_runtime(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.undo()
    with pytest.raises(RuntimeError, match="runtime_baseline_hash differs from the R5 freeze"):
        budgeted.verify_batch_identity()


# 功能：验证 batch cap 把缓存 token 纳入累计并在超额后停止唯一试测。
# 设计：离线 usage 刻意跨过低测试额度，核对超额数、停止原因及启动次数。
def test_v3_batch_cap_counts_cache_and_stops_after_trial(tmp_path: Path) -> None:
    started: list[str] = []
    usage = _usage(input_tokens=8, output_tokens=4)

    # 记录被预算循环调用的题目，同时生成不依赖 Provider 的 scored 结果。
    def run_fake(case_id: str, output_dir: Path, resume_from: Path | None) -> int:
        started.append(case_id)
        return _fake_cli(case_id, output_dir, resume_from, usage=usage)

    report = budgeted.run_budgeted_batch(
        output_dir=tmp_path / "token-capped",
        max_trials=1,
        max_tokens=12,
        command_runner=run_fake,
    )

    assert started == ["HC02"]
    assert report["launched_trial_count"] == 1
    assert report["usage"]["total_tokens_including_cache"] == 14
    assert report["token_cap_overshoot"] == 2
    assert report["stop_reason"] == "TOKEN_CAP_REACHED_AFTER_TRIAL"
    assert report["status"] == "STOPPED"


# 功能：验证默认正式批次仅启动一次 HC02。
# 设计：以低用量离线成功结果通过默认入口，核对固定题目和启动上限。
def test_v3_default_batch_starts_only_hc02_once(tmp_path: Path) -> None:
    started: list[str] = []

    # 记录新启动的 case，并写入合法的离线 usage 与结果文件。
    def run_fake(case_id: str, output_dir: Path, resume_from: Path | None) -> int:
        started.append(case_id)
        return _fake_cli(case_id, output_dir, resume_from, usage=_usage())

    report = budgeted.run_budgeted_batch(
        output_dir=tmp_path / "two-cases",
        command_runner=run_fake,
    )

    assert started == ["HC02"]
    assert report["launched_trial_count"] == 1
    assert report["launched_in_this_run_count"] == 1
    assert report["status"] == "COMPLETE"
    assert report["stop_reason"] == "ALL_CASES_COMPLETED"


# 功能：验证恢复时只读复用已评分 HC02 trial 且不会再次启动。
# 设计：先生成完整单题批次，再恢复到新目录，核对原始缓存用量保留且没有新启动。
def test_v3_resume_reuses_scored_hc02_without_relaunch(tmp_path: Path) -> None:
    source = tmp_path / "first-run"
    first_usage = _usage(input_tokens=10, output_tokens=2)

    # 第一阶段运行唯一题目，以生成同协议且完整评分的续跑来源。
    def run_first(case_id: str, output_dir: Path, resume_from: Path | None) -> int:
        return _fake_cli(case_id, output_dir, resume_from, usage=first_usage)

    first = budgeted.run_budgeted_batch(
        output_dir=source,
        max_trials=1,
        max_tokens=100,
        command_runner=run_first,
    )
    assert first["stop_reason"] == "ALL_CASES_COMPLETED"

    started: list[str] = []

    # 恢复时完整复用 HC02 来源结果，不允许再次启动 Agent。
    def run_second(case_id: str, output_dir: Path, resume_from: Path | None) -> int:
        started.append(case_id)
        return _fake_cli(case_id, output_dir, resume_from, usage=_usage(20, 3))

    resumed = budgeted.run_budgeted_batch(
        output_dir=tmp_path / "resumed-run",
        max_trials=1,
        max_tokens=100,
        resume_from=source,
        command_runner=run_second,
    )

    assert started == []
    assert [row["case_id"] for row in resumed["trials"]] == ["HC02"]
    assert resumed["trials"][0]["origin"] == "reused"
    assert resumed["launched_trial_count"] == 1
    assert resumed["usage"]["total_tokens_including_cache"] == 14
    assert resumed["status"] == "COMPLETE"


# 功能：验证恢复遇到未评分 trial 时保留结果并拒绝再次调用 CLI。
# 设计：先离线写入 NOT_SCORED 来源，再用必失败替身断言恢复路径在新启动前停止。
def test_v3_resume_never_retries_an_unscored_trial(tmp_path: Path) -> None:
    source = tmp_path / "unscored-source"

    # 以 Provider 错误形态模拟无评分的历史 trial，不触发任何网络请求。
    def run_unscored(case_id: str, output_dir: Path, resume_from: Path | None) -> int:
        return _fake_cli(
            case_id,
            output_dir,
            resume_from,
            usage=_usage(),
            score_status="NOT_SCORED",
        )

    initial = budgeted.run_budgeted_batch(
        output_dir=source,
        command_runner=run_unscored,
    )
    assert initial["stop_reason"] == "UNSCORED_TRIAL"

    # 若恢复尝试启动任何模型 trial，测试立即失败。
    resumed = budgeted.run_budgeted_batch(
        output_dir=tmp_path / "must-stop",
        resume_from=source,
        command_runner=lambda *_args: pytest.fail("未评分 trial 不得重试"),
    )

    assert resumed["launched_trial_count"] == 1
    assert resumed["stop_reason"] == "PRIOR_UNSCORED_TRIAL_NOT_RETRIED"
    assert resumed["status"] == "STOPPED"


# 功能：验证恢复来源必须绑定相同的 v3 plan hash。
# 设计：其余身份值复制自真实 freeze，仅篡改 plan hash，确保启动前被拒绝。
def test_v3_resume_rejects_a_different_batch_plan(tmp_path: Path) -> None:
    identity = budgeted.verify_batch_identity()
    source = tmp_path / "different-plan"
    source.mkdir()
    (source / "budgeted_batch_manifest.json").write_text(
        json.dumps(
            {
                "protocol_version": identity["plan"]["protocol_version"],
                "batch_plan_sha256": "different-plan-hash",
                "runtime_baseline_hash": identity["runtime_baseline_hash"],
                "evaluation_protocol_hash": identity["evaluation_protocol_hash"],
                "suite_hash": identity["suite_hash"],
                "max_tokens_including_cache": 400_000,
                "trials": [],
                "launched_trial_count": 0,
            }
        ),
        encoding="utf-8",
    )

    with pytest.raises(RuntimeError, match="resume source identity"):
        budgeted.run_budgeted_batch(
            output_dir=tmp_path / "must-not-start",
            resume_from=source,
            command_runner=lambda *_args: pytest.fail("plan mismatch must stop before trial"),
        )


# 功能：验证 HC02 CLI 收到含缓存 400000 token 的真实单题预算参数。
# 设计：替换 subprocess.run 捕获最终 argv，避免启动 CLI、Agent 或 Provider。
def test_hc02_cli_passes_400000_token_limit(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    captured: dict[str, object] = {}

    # 只捕获命令参数和运行目录，不创建模型调用进程。
    def fake_subprocess_run(command: list[str], *, cwd: Path, check: bool) -> object:
        captured["command"] = command
        captured["cwd"] = cwd
        captured["check"] = check
        return type("Completed", (), {"returncode": 0})()

    monkeypatch.setattr(budgeted.subprocess, "run", fake_subprocess_run)
    assert budgeted._run_hc02_cli_case("HC02", tmp_path / "HC02", None) == 0

    command = captured["command"]
    assert isinstance(command, list)
    assert command[command.index("--case") + 1] == "HC02"
    assert command[command.index("--max-model-responses") + 1] == "39"
    assert command[command.index("--max-tokens-including-cache") + 1] == "400000"
    assert captured["cwd"] == budgeted.PROJECT_ROOT
    assert captured["check"] is False


# 功能：验证低额度入口拒绝启动 HC08 或继续恢复任何 trial。
# 设计：直接调用离线命令构造器并断言在 subprocess 前拒绝不允许的输入。
def test_hc02_cli_rejects_other_cases_and_resume(tmp_path: Path) -> None:
    with pytest.raises(RuntimeError, match="only permits a fresh HC02 launch"):
        budgeted._run_hc02_cli_case("HC08", tmp_path / "HC08", None)
    with pytest.raises(RuntimeError, match="only permits a fresh HC02 launch"):
        budgeted._run_hc02_cli_case("HC02", tmp_path / "HC02", tmp_path / "resume")
