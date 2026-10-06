"""在独立身份下运行一次 HC02 default→variant A/B 配对。"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
for entry in (ROOT, ROOT / "src"):
    if str(entry) not in sys.path:
        sys.path.insert(0, str(entry))

from experiments.phase7b_probe_audit import run_prompt_ab_isolated as engine  # noqa: E402

_ORIGINAL_COMPARE_PAIRS = engine._compare_pairs

RUN_ID = "phase7b-hc02-prompt-ab-single-pair-v2-20260929"
PLAN_PATH = HERE / "prompt_ab_single_pair_v2_plan_20260929.json"
REPORT_PATH = HERE / "prompt_ab_single_pair_v2_report_20260929.md"
OUTPUT_ROOT = ROOT / "eval_output" / RUN_ID
OFFLINE_GATE_PATH = HERE / "offline_acceptance_gate_v2_20260929.json"
MAX_STEPS = 55
WALL_TIMEOUT_SECONDS = 480
MAX_MODEL_RESPONSES = 55
MAX_TOKENS_PER_TRIAL = 1_440_000
MAX_TOKENS_TOTAL = 3_000_000
SCHEDULE = ((1, "default"), (1, "variant"))
MAX_HISTORICAL_RESPONSE_TOKENS = 53_022
TOKEN_HEADROOM_PER_TRIAL = 60_000


# 配置共享 trial 引擎使用本次唯一计划、输出目录和两槽 A/B 额度。
def _configure_engine() -> None:
    engine.RUN_ID = RUN_ID
    engine.PLAN_PATH = PLAN_PATH
    engine.REPORT_PATH = REPORT_PATH
    engine.OUTPUT_ROOT = OUTPUT_ROOT
    engine.RUNNER_PATH = Path(__file__).resolve()
    engine.MAX_STEPS = MAX_STEPS
    engine.WALL_TIMEOUT_SECONDS = WALL_TIMEOUT_SECONDS
    engine.MAX_MODEL_RESPONSES = MAX_MODEL_RESPONSES
    engine.MAX_TOKENS_PER_TRIAL = MAX_TOKENS_PER_TRIAL
    engine.MAX_TOKENS_TOTAL = MAX_TOKENS_TOTAL
    engine.SCHEDULE = SCHEDULE
    engine._compare_pairs = _compare_single_pair
    engine._render_report = _render_single_pair_report


# 以固定 JSON 编码计算当前配对计划的身份指纹。
def _canonical_hash(value: Any) -> str:
    data = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(data.encode("utf-8")).hexdigest()


# 构造并冻结仅包含一组 AB 槽位的计划与单次响应余量理由。
def _prepare_plan() -> dict[str, Any]:
    _configure_engine()
    if OFFLINE_GATE_PATH.is_file():
        offline_gate = json.loads(OFFLINE_GATE_PATH.read_text(encoding="utf-8"))
    else:
        raise RuntimeError("new zero-API offline acceptance gate is missing")
    if offline_gate.get("status") != "PASS" or offline_gate.get("real_api_called") is not False:
        raise RuntimeError("new zero-API offline acceptance gate did not pass")
    plan = engine._prepare_plan()
    plan["question"] = (
        "Runtime 副作用与验证改进后，HC02 的工作区优先提示是否改变单次完成结果与执行代价？"
    )
    plan["design"] = "仅运行一个 fresh-workspace AB 配对：default 后接 variant；每臂最多启动一次。"
    plan["budget"].update(
        {
            "schedule": [{"pair": pair, "arm": arm} for pair, arm in SCHEDULE],
            "max_trial_launches_total": len(SCHEDULE),
            "max_steps_per_trial": MAX_STEPS,
            "wall_timeout_seconds_per_trial": WALL_TIMEOUT_SECONDS,
            "max_model_responses_per_trial": MAX_MODEL_RESPONSES,
            "max_tokens_per_trial_including_cache": MAX_TOKENS_PER_TRIAL,
            "max_tokens_total_including_cache": MAX_TOKENS_TOTAL,
            "budget_adjustment_reason": (
                f"历史四槽最大单响应用量为 {MAX_HISTORICAL_RESPONSE_TOKENS:,} tokens；"
                f"每臂 1,440,000 上限为该观测值预留至少 {TOKEN_HEADROOM_PER_TRIAL:,} tokens，"
                "总额度 3,000,000 可在首臂按历史最大单响应超额后继续完整预留第二臂。"
            ),
            "token_boundary": "每个完整 provider response 后检查；单个在途响应可能跨过单臂上限。",
        }
    )
    plan["primary_metrics"] = [
        "完整 FULL 配对的含缓存评测 token、provider 响应数、首改前用量和 wall time。",
        "同时报告 correctness、工具 timeout、外部源码探查与 unknown。",
    ]
    plan["interpretation_rules"] = [
        "仅一组配对，只作个案探索性描述，不作统计显著性或稳定节流结论。",
        "任一槽未达到 SCORED/FULL 或用量不完整时不估计提示效果。",
        "每个槽最多启动一次，不重试、不创建第二组配对。",
        "含缓存 token 是评测额度单位，不等于美元成本；context_pct 只表示上下文占用。",
    ]
    plan["offline_gate_evidence"] = {
        "path": OFFLINE_GATE_PATH.relative_to(ROOT).as_posix(),
        "sha256": hashlib.sha256(OFFLINE_GATE_PATH.read_bytes()).hexdigest(),
        "real_api_called": False,
    }
    plan["identity"]["source_hashes"]["shared_trial_engine_sha256"] = hashlib.sha256(
        Path(engine.__file__).read_bytes()
    ).hexdigest()
    plan["identity"]["source_hashes"]["offline_gate_sha256"] = hashlib.sha256(
        OFFLINE_GATE_PATH.read_bytes()
    ).hexdigest()
    plan["plan_fingerprint_sha256"] = _canonical_hash(
        {key: value for key, value in plan.items() if key != "plan_fingerprint_sha256"}
    )
    engine._write_json(PLAN_PATH, plan)
    return plan


# 校验共享 runner 的来源哈希、固定两槽计划和本地离线 gate 后才允许请求模型。
def _verify_plan(plan: dict[str, Any]) -> None:
    _configure_engine()
    loaded = engine._load_hc02()
    engine._verify_plan(plan, loaded)
    identity = plan.get("identity", {})
    hashes = identity.get("source_hashes", {})
    unsigned = {key: value for key, value in plan.items() if key != "plan_fingerprint_sha256"}
    gate_hash = hashlib.sha256(OFFLINE_GATE_PATH.read_bytes()).hexdigest()
    if (
        plan.get("plan_fingerprint_sha256") != _canonical_hash(unsigned)
        or hashes.get("shared_trial_engine_sha256")
        != hashlib.sha256(Path(engine.__file__).read_bytes()).hexdigest()
        or hashes.get("offline_gate_sha256") != gate_hash
        or plan.get("offline_gate_evidence", {}).get("sha256") != gate_hash
        or plan.get("budget", {}).get("schedule")
        != [{"pair": pair, "arm": arm} for pair, arm in SCHEDULE]
        or plan.get("budget", {}).get("max_trial_launches_total") != 2
        or plan.get("budget", {}).get("max_steps_per_trial") != MAX_STEPS
        or plan.get("budget", {}).get("wall_timeout_seconds_per_trial")
        != WALL_TIMEOUT_SECONDS
        or plan.get("budget", {}).get("max_model_responses_per_trial") != MAX_MODEL_RESPONSES
        or plan.get("budget", {}).get("max_tokens_per_trial_including_cache")
        != MAX_TOKENS_PER_TRIAL
        or plan.get("budget", {}).get("max_tokens_total_including_cache") != MAX_TOKENS_TOTAL
    ):
        raise RuntimeError("single-pair plan identity or budget does not match current inputs")


# 只比较配对 1 的 default 与 variant，不生成不存在的第二配对记录。
def _compare_single_pair(trials: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [row for row in _ORIGINAL_COMPARE_PAIRS(trials) if row.get("pair") == 1]


# 渲染单组配对的结果与额度口径，不引入多重比较解释。
def _render_single_pair_report(manifest: dict[str, Any]) -> str:
    trials = manifest.get("trials", [])
    by_arm = {row.get("arm"): row for row in trials}
    comparisons = manifest.get("comparisons", [])
    comparison = next((row for row in comparisons if row.get("pair") == 1), None)
    lines = [
        "# Phase 7B HC02 工作区优先提示：单组隔离 A/B",
        "",
        f"- 实验身份：`{RUN_ID}`；状态：`{manifest.get('status')}`。",
        f"- 预注册指纹：`{manifest.get('plan_fingerprint_sha256')}`。",
        "- 顺序：default → variant；每臂最多启动一次；不进行重试或第二组配对。",
        "- 单组结果只作探索性个案描述，不作统计显著性或稳定节流结论。",
        f"- 单臂额度：{MAX_STEPS} steps、{WALL_TIMEOUT_SECONDS} 秒、"
        f"{MAX_MODEL_RESPONSES} 个响应、{MAX_TOKENS_PER_TRIAL:,} 含缓存 tokens；"
        f"总额度 {MAX_TOKENS_TOTAL:,} 含缓存 tokens。",
        f"- 预算余量依据：历史最大单响应 {MAX_HISTORICAL_RESPONSE_TOKENS:,} tokens；"
        f"本次按每臂 {TOKEN_HEADROOM_PER_TRIAL:,} tokens 预留。",
        "- 含缓存 tokens 是评测额度单位，不表示美元成本；上下文占用率单独使用 context_pct。",
        "",
        "## Trial 结果",
        "",
        "| 配对 / arm | 评分 | target/regression/hidden | 含缓存 tokens | 响应 | "
        "结构化编辑 (次/事件) | Bash 源码修改 (次/事件) | Bash 源文件 | "
        "首源码修改前 tokens / 响应 | timeout | wall 秒 |",
        "|---|---|---|---:|---:|---|---|---|---|---:|---:|",
    ]
    for arm in ("default", "variant"):
        row = by_arm.get(arm, {})
        usage = row.get("token_usage", {})
        correctness = row.get("correctness", {})
        first_edit = row.get("first_edit", {})
        structured = (
            f"{first_edit.get('structured_edit_call_count', 0)} / "
            f"{first_edit.get('first_structured_edit_event_index') or '—'}"
        )
        bash_source = (
            f"{first_edit.get('bash_source_change_call_count', 0)} / "
            f"{first_edit.get('first_bash_source_change_event_index') or '—'}"
        )
        bash_files = ", ".join(first_edit.get("bash_source_changed_files", [])) or "—"
        lines.append(
            "| 1 / {arm} | {score}/{classification} | {target}/{regression}/{hidden} | "
            "{tokens} | {responses} | {structured} | {bash_source} | {bash_files} | "
            "{before_tokens} / {before_responses} | "
            "{timeouts} | {wall} |".format(
                arm=arm,
                score=row.get("score_status"),
                classification=row.get("classification"),
                target=correctness.get("target"),
                regression=correctness.get("regression"),
                hidden=correctness.get("hidden"),
                tokens=usage.get("total_tokens_including_cache"),
                responses=usage.get("provider_response_count"),
                structured=structured,
                bash_source=bash_source,
                bash_files=bash_files,
                before_tokens=first_edit.get("tokens_before_first_source_change"),
                before_responses=first_edit.get("provider_responses_before_first_source_change"),
                timeouts=row.get("tool_timeout_count"),
                wall=row.get("wall_time_seconds"),
            )
        )
    lines.extend(["", "## 配对比较", ""])
    if comparison is None or not comparison.get("comparable_full_pair"):
        lines.append("两臂未同时达到 SCORED/FULL 且用量完整；不估计提示效果。")
    else:
        delta = comparison.get("variant_minus_default", {})
        lines.extend(
            [
                "差值按 variant − default 计算。单组结果只作探索性个案描述。",
                "",
                f"- 含缓存评测 tokens：{delta.get('tokens_including_cache')}。",
                f"- Provider 响应数：{delta.get('provider_responses')}。",
                f"- 首次真实源码修改前 tokens / responses："
                f"{delta.get('tokens_before_first_source_change')} / "
                f"{delta.get('provider_responses_before_first_source_change')}。",
                f"- Wall time：{delta.get('wall_time_seconds')} 秒。",
            ]
        )
    lines.extend(
        [
            "",
            "## 证据边界",
            "",
            "token 上限在每个完整 Provider response 后检查；"
            "最后一个在途响应可能使单臂用量跨过上限。",
            "实际 system hash 可包含运行时动态环境说明；登记提示 hash、提示在场和 "
            "appendix 出现次数分别审计。",
            "结构化编辑与 Bash 检出的 Python 源码变化分列；"
            "事件序号是日志记录位置，不是 Agent step。",
            "",
            "## 产物",
            "",
            f"- 计划：`{PLAN_PATH.relative_to(ROOT).as_posix()}`",
            f"- 清单：`eval_output/{RUN_ID}/experiment_run_manifest.json`",
            f"- 比较：`eval_output/{RUN_ID}/comparison.json`",
            "",
        ]
    )
    return "\n".join(lines)


# 执行已冻结的两槽计划，并仅在两槽均归档验证后标记配对批次完成。
async def _run(plan: dict[str, Any]) -> dict[str, Any]:
    _verify_plan(plan)
    manifest = await engine._run(plan)
    if len(manifest.get("trials", [])) == 2 and all(
        row.get("launch_state") == "VALIDATED" for row in manifest["trials"]
    ):
        manifest["status"] = "COMPLETE"
    manifest["completed_at"] = engine._now()
    engine._write_json(OUTPUT_ROOT / "experiment_run_manifest.json", manifest)
    engine._write_json(OUTPUT_ROOT / "comparison.json", manifest.get("comparisons", []))
    REPORT_PATH.write_text(_render_single_pair_report(manifest), encoding="utf-8")
    return manifest


# 提供离线计划创建与最多一组真实 A/B 的显式入口。
def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--prepare", action="store_true", help="仅本地预检并冻结两槽计划。")
    args = parser.parse_args()
    if args.prepare:
        plan = _prepare_plan()
        print(
            json.dumps(
                {
                    "status": "PREREGISTERED",
                    "plan_fingerprint_sha256": plan["plan_fingerprint_sha256"],
                    "real_api_called": False,
                }
            )
        )
        return
    plan = json.loads(PLAN_PATH.read_text(encoding="utf-8-sig"))
    manifest = asyncio.run(_run(plan))
    print(
        json.dumps(
            {
                "status": manifest["status"],
                "trial_count": len(manifest.get("trials", [])),
                "comparable_full_pair_count": sum(
                    row.get("comparable_full_pair") is True
                    for row in manifest.get("comparisons", [])
                ),
                "report": REPORT_PATH.relative_to(ROOT).as_posix(),
            }
        )
    )


if __name__ == "__main__":
    main()
