"""
Baseline 运行结果固化（D: 固化 v1）。

职责：把冻结清单（baseline_v1_manifest.json 的 case_hash）与一次真实运行的
report.md 输出逐 case 对齐，产出 machine-readable 的基线结果，便于后续重跑比对。

设计约束（Phase 12 D）：
- 只读解析 report.md，不重跑 Agent、不调用 LLM；
- 用 manifest 的 case_hash 锚定「跑的是哪版用例」，结果漂移可检出；
- 不修改 Agent 核心 / Grader / 现有用例集。

v1.1（Phase 13A，仅解析层修正，不改评分语义）：
- 解析每个 case 的**全部** repeat 行（原实现只取第一条，repeats>1 会丢样本）；
- 修正 metrics key 残留单引号的缺陷（原 'steps' → key 为 "'steps'"，取不到值）；
- 汇总同时给出 trial 级（Task Success Rate）与 case 级（pass^N / reliable）两种口径，
  以适配 Phase 13 的 repeats=3 可靠性复测与后续 H0/H1 A/B。
"""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

# report.md 中单次 trial 的摘要行，形如：
# - repeat 0: status=pass agent=success false_success=False metrics={'steps': 2, ...}
TRIAL_LINE_RE = re.compile(
    r"^- repeat (?P<repeat>\d+):\s*"
    r"status=(?P<status>\w+)\s+"
    r"agent=(?P<agent>\w+)\s+"
    r"false_success=(?P<fs>\w+)\s+"
    r"metrics=(?P<metrics>.*)$"
)


def _coerce(raw: str) -> Any:
    """把 report 中的字面量转成 Python 值：bool → int → float → 原字符串。"""
    v = raw.strip().strip("'\"")
    low = v.lower()
    if low in ("true", "false"):
        return low == "true"
    try:
        return int(v)
    except ValueError:
        pass
    try:
        return float(v)
    except ValueError:
        return v


def _parse_metrics(payload: str) -> dict[str, Any]:
    """解析 metrics={...} 的负载。

    report 里是 Python dict 的 repr（key 带单引号），需去引号后再按 k:v 切分，
    否则调用方用 metrics["steps"] 永远取不到值（v1.0 的缺陷）。
    """
    body = payload.strip()
    if body.startswith("{") and body.endswith("}"):
        body = body[1:-1]
    out: dict[str, Any] = {}
    for chunk in body.split(","):
        if ":" not in chunk:
            continue
        key, value = chunk.split(":", 1)
        out[key.strip().strip("'\"")] = _coerce(value)
    return out


def _parse_trials(body: str) -> list[dict[str, Any]]:
    """从 case 小节正文中解析出全部 repeat 行，按 repeat 序号排序。"""
    trials: list[dict[str, Any]] = []
    for line in body.splitlines():
        m = TRIAL_LINE_RE.match(line.strip())
        if not m:
            continue
        trials.append(
            {
                "repeat": int(m.group("repeat")),
                "status": m.group("status"),
                "agent": m.group("agent"),
                "false_success": m.group("fs") == "True",
                "metrics": _parse_metrics(m.group("metrics")),
            }
        )
    trials.sort(key=lambda t: t["repeat"])
    return trials


def parse_report(report_path: Path) -> dict[str, dict[str, Any]]:
    """解析 report.md，返回 {case_id: {suite, trials:[{repeat,status,agent,false_success,metrics}]}}。"""
    text = Path(report_path).read_text(encoding="utf-8")
    parts = re.split(r"^## (.+?) \((.+?)\)\s*$", text, flags=re.M)
    out: dict[str, dict[str, Any]] = {}
    for i in range(1, len(parts), 3):
        cid = parts[i].strip()
        suite = parts[i + 1].strip()
        out[cid] = {"suite": suite, "trials": _parse_trials(parts[i + 2])}
    return out


def _aggregate_metrics(trials: list[dict[str, Any]]) -> tuple[dict[str, Any], dict[str, Any]]:
    """把一个 case 多次 trial 的 metrics 汇总为 (total, mean)。

    只累加数值型指标；非数值（不会出现，留作防御）跳过。
    """
    keys: list[str] = []
    for t in trials:
        for k in t["metrics"]:
            if k not in keys:
                keys.append(k)
    total: dict[str, Any] = {}
    mean: dict[str, Any] = {}
    for k in keys:
        values = [t["metrics"][k] for t in trials if isinstance(t["metrics"].get(k), (int, float))]
        if not values:
            continue
        s = sum(values)
        total[k] = s
        mean[k] = round(s / len(values), 2)
    return total, mean


def _case_entry(cid: str, r: dict[str, Any], hash_by_id: dict, version_by_id: dict) -> dict[str, Any]:
    trials = r["trials"]
    passed_trials = sum(1 for t in trials if t["status"] == "pass")
    infra_trials = sum(1 for t in trials if t["status"] == "infra_error")
    fs_trials = sum(1 for t in trials if t["false_success"])
    all_passed = bool(trials) and passed_trials == len(trials)
    if all_passed:
        status = "pass"
    elif infra_trials:
        status = "infra_error"
    else:
        status = "fail"
    total, mean = _aggregate_metrics(trials)
    return {
        "id": cid,
        "suite": r["suite"],
        "version": version_by_id.get(cid),
        "case_hash": hash_by_id.get(cid),
        "repeats": len(trials),
        "trials": trials,
        "status": status,
        "passed": all_passed,
        "passed_trials": passed_trials,
        "false_success_trials": fs_trials,
        "infra_error_trials": infra_trials,
        "metrics_total": total,
        "metrics_mean": mean,
    }


def _summarize(items: list[dict[str, Any]]) -> dict[str, Any]:
    """汇总一组 case entry：trial 级与 case 级两种口径同时给出。

    - total/passed/pass_rate：trial 级（Task Success Rate）；repeats=1 时与 case 级恒等。
    - all_pass_cases/reliable_pass_rate：case 级 pass^N（要求该 case 全部 trial 通过）。
    """
    cases = len(items)
    trials = sum(i["repeats"] for i in items)
    passed_trials = sum(i["passed_trials"] for i in items)
    fs = sum(i["false_success_trials"] for i in items)
    infra = sum(i["infra_error_trials"] for i in items)
    # 可评估 trial = 排除外部依赖故障；infra_error 既不计入通过也不计入分母
    evaluable_trials = sum(i["repeats"] - i["infra_error_trials"] for i in items)
    all_pass = sum(1 for i in items if i["passed"])
    tool_failed = sum(i["metrics_total"].get("tool_failed", 0) for i in items)
    return {
        "cases": cases,
        "total": trials,
        "evaluable": evaluable_trials,
        "passed": passed_trials,
        "failed": evaluable_trials - passed_trials,
        "pass_rate": (passed_trials / evaluable_trials) if evaluable_trials else 0.0,
        "false_success": fs,
        "infra_error": infra,
        "all_pass_cases": all_pass,
        "reliable_pass_rate": (all_pass / cases) if cases else 0.0,
        "tool_failed_total": tool_failed,
        "elapsed_seconds_total": round(
            sum(i["metrics_total"].get("elapsed_seconds", 0) for i in items), 2
        ),
    }


def _suite_summary(items: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """按 suite 分组汇总，供后续能力 slice / A/B 对比使用。"""
    buckets: dict[str, list[dict[str, Any]]] = {}
    for e in items:
        buckets.setdefault(e["suite"], []).append(e)
    return {suite: _summarize(v) for suite, v in sorted(buckets.items())}


def build_baseline_results(
    *,
    manifest_path: Path,
    report_path: Path,
    model: str,
    repeats: int = 1,
    environment_type: str = "local",
) -> dict[str, Any]:
    """对齐 manifest 的 case_hash 与 report.md 的运行结果，产出基线结果清单。"""
    manifest = json.loads(Path(manifest_path).read_text(encoding="utf-8"))
    run = parse_report(report_path)

    hash_by_id = {c["id"]: c["case_hash"] for c in manifest["cases"]}
    version_by_id = {c["id"]: c["version"] for c in manifest["cases"]}

    main, sanity = [], []
    for cid, r in run.items():
        entry = _case_entry(cid, r, hash_by_id, version_by_id)
        if r["suite"] == "model_sanity":
            sanity.append(entry)
        else:
            main.append(entry)
    main.sort(key=lambda e: (e["suite"], e["id"]))
    sanity.sort(key=lambda e: e["id"])

    return {
        "benchmark_name": manifest["benchmark_name"],
        "generated_at": datetime.now(UTC).isoformat(),
        "model": model,
        "environment_type": environment_type,
        "repeats": repeats,
        "git_available": manifest.get("git_available"),
        "git_commit": manifest.get("git_commit"),
        "git_dirty": manifest.get("git_dirty"),
        "case_hash_algorithm": manifest.get("case_hash_algorithm"),
        "main_summary": _summarize(main),
        "suite_summary": _suite_summary(main),
        "model_sanity_summary": _summarize(sanity),
        "cases": main + sanity,
    }


def write_baseline_results(
    path: Path,
    *,
    manifest_path: Path,
    report_path: Path,
    model: str,
    repeats: int = 1,
    environment_type: str = "local",
) -> dict[str, Any]:
    """生成并写入基线结果 JSON（原子写）。"""
    results = build_baseline_results(
        manifest_path=manifest_path,
        report_path=report_path,
        model=model,
        repeats=repeats,
        environment_type=environment_type,
    )
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(
        json.dumps(results, ensure_ascii=False, indent=2, sort_keys=False) + "\n",
        encoding="utf-8",
    )
    tmp.replace(path)
    return results


if __name__ == "__main__":
    # 从一次真实运行的 report.md 固化结果 JSON（需先 load_dotenv 以读取模型配置）。
    import argparse
    import sys

    from dotenv import load_dotenv

    load_dotenv()
    from kama_claude.core.config import get_config

    p = argparse.ArgumentParser(description="固化 KamaEval baseline 运行结果")
    p.add_argument("--report", required=True, help="report.md 路径")
    p.add_argument("--out", required=True, help="输出 JSON 路径")
    p.add_argument("--manifest", help="冻结清单路径", default="evals/baselines/baseline_v1_manifest.json")
    p.add_argument("--repeats", type=int, default=1)
    a = p.parse_args()

    res = write_baseline_results(
        Path(a.out),
        manifest_path=Path(a.manifest),
        report_path=Path(a.report),
        model=get_config().llm.default_model,
        repeats=a.repeats,
    )
    s = res["main_summary"]
    print(
        f"wrote {a.out}: cases={s['cases']} trials={s['total']} "
        f"pass_rate={s['pass_rate']:.0%} pass^N={s['all_pass_cases']}/{s['cases']}",
        file=sys.stderr,
    )
