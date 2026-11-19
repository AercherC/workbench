"""一次固定小样本对照；复用公开评测运行、审核和账本，不提供自动追分。"""
from __future__ import annotations

import argparse
import ast
import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

from learning.public_eval import (LocalTool, load_cases, run_case, restore_ledger,
                                  write_json, configured_langfuse, answer_available)

MEMORY_IDS = ("118b2229", "6aeb4375")
TOOL_IDS = ("simple_python_1", "simple_python_2", "multiple_0", "irrelevance_0")


def schema_for_transport(value):
    """保留完整 BFCL schema，仅转换 JSON Schema 类型拼写。"""
    if isinstance(value, list):
        return [schema_for_transport(v) for v in value]
    if not isinstance(value, dict):
        return value
    result = {k: schema_for_transport(v) for k, v in value.items()}
    if result.get("type") == "dict":
        result["type"] = "object"
    elif result.get("type") == "float":
        result["type"] = "number"
    return result


class SimulatedTool(LocalTool):
    """只记录调用，不伪装官方业务环境或执行成功。"""
    async def execute(self, **kwargs):
        self.state.setdefault("simulated_calls", []).append({"name": self.name, "arguments": kwargs})
        return "Simulation only: call recorded; business execution and final state unavailable."


def official_ast(root: Path, case: dict, calls: list[dict], reference: dict) -> dict:
    """直接执行固定版本 Python checker；仅隔离不使用的模型/Java/JS加载依赖。"""
    if case["id"].startswith("irrelevance"):
        return {"valid": not calls, "basis": "BFCL irrelevance: no function call"}
    source = root / "third-party/bfcl_eval/eval_checker/ast_eval/ast_checker.py"
    tree = ast.parse(source.read_text(encoding="utf-8"))
    tree.body = [n for n in tree.body if not isinstance(n, (ast.Import, ast.ImportFrom))]
    # 固定 Python 子集仅使用这些导入；与官方 OpenAI 名称转换相同。
    import re
    scope = {"re": re, "Language": SimpleNamespace(PYTHON="Python", JAVA="Java", JAVASCRIPT="JavaScript"),
             "MODEL_CONFIG_MAPPING": {"eval": SimpleNamespace(underscore_to_dot=True)}}
    exec(compile(tree, str(source), "exec"), scope)
    outputs = [{c["name"]: c["arguments"]} for c in calls]
    category = "multiple" if case["id"].startswith("multiple") else "simple_python"
    return scope["ast_checker"](case["functions"], outputs, reference["ground_truth"], "Python", category, "eval")


def prepare(root: Path, data: Path) -> None:
    """在任何真实调用前冻结题目和输入，参考答案仅写入评分文件。"""
    cases, gold = load_cases(data, conditions=[(q, "cross-session") for q in MEMORY_IDS])
    cases = [c for c in cases if c["id"].split(":")[0] in MEMORY_IDS]
    tool_gold = []
    for category in ("simple_python", "multiple", "irrelevance"):
        path = root / f"third-party/bfcl_eval/data/BFCL_v4_{category}.json"
        selected = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()
                    if json.loads(line)["id"] in TOOL_IDS]
        for row in selected:
            assert len(row["question"]) == 1 and len(row["question"][0]) == 1
            cases.append({"id": row["id"], "condition": "bfcl", "question": row["question"][0][0]["content"],
                          "original_question": row["question"], "functions": row["function"]})
        if category != "irrelevance":
            path = root / f"third-party/bfcl_eval/data/possible_answer/BFCL_v4_{category}.json"
            tool_gold.extend(json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()
                             if json.loads(line)["id"] in TOOL_IDS)
    write_json(root / "cases.json", cases)
    write_json(root / "grading-only.json", {"memory": gold, "tools": tool_gold})
    write_json(root / "protocol.json", {"memory_ids": MEMORY_IDS, "tool_ids": TOOL_IDS,
        "groups": ["A0", "A1", "B1"], "planned_memory": 6, "planned_tools": 8,
        "budget": 400000, "single_attempt": True, "reserve": "JSON input characters + maximum output tokens",
        "model": "deepseek-flash", "preset": "public-small", "temperature": 0.1,
        "max_tokens": 8192, "context": 200000, "reasoning_effort": None, "iterations": 4,
        "extraction_max_tokens": 4096, "lme_revision": "98d7416c24c778c2fee6e6f3006e7a073259d48f",
        "bfcl_revision": "6ea57973c7a6097fd7c5915698c54c17c5b1b6c8",
        "a0_revision": "130f4edefebdd6e0191fd9f97da930169912dce5",
        "qa_rubric": "Official question-type semantics, core answer separate from unsupported extras; disputed references preserved. Dates strict locally; no automatic off-by-one allowance.",
        "retrieval": "N/A unless delivered projection can be checked for required facts on the same denominator",
        "judge": "model-assisted, non-official; execution operator non-blind if no separate masked annotator",
        "execution_and_final_state": None})


async def run(root: Path, group: str, config: Path, phase: str, selected: list[str] | None):
    """每题一次；恢复仅允许已暂停审核的题，账本从所有组恢复。"""
    from nanobot.providers.factory import load_provider_snapshot
    import nanobot
    expected = root / "a0/nanobot" if group == "A0" else Path(__file__).resolve().parents[1] / "nanobot"
    if Path(nanobot.__file__).resolve().parent != expected.resolve():
        raise ValueError("runtime path does not match group")
    prior = []
    for path in root.glob("runs/*/run.json"):
        prior.extend(json.loads(path.read_text(encoding="utf-8"))["calls"])
    ledger = restore_ledger(prior, 400000, single_attempt=True)
    snapshot = load_provider_snapshot(config, preset_name="public-small")
    # 限定本次已核对的零 SDK 重试 Provider，避免静默接受其他网络重放实现。
    if type(snapshot.provider).__name__ != "OpenAICompatProvider":
        raise ValueError(f"single-attempt provider unsupported: {type(snapshot.provider).__name__}")
    client, lf_config = configured_langfuse(True)
    try:
        for case in json.loads((root / "cases.json").read_text(encoding="utf-8")):
            if selected and case["id"] not in selected:
                continue
            if group == "B1" and case["condition"] == "bfcl":
                continue
            directory = root / "runs" / (group + "-" + case["id"].replace(":", "_"))
            if directory.exists() and phase != "resume":
                continue
            ledger.before_call()
            row = await run_case(case, "B" if group == "B1" else "A", directory,
                provider=snapshot.provider, extractor=snapshot.provider, ledger=ledger,
                model=snapshot.model, context_window_tokens=snapshot.context_window_tokens,
                extraction_max_tokens=4096, phase=phase, langfuse_client=client,
                langfuse_configuration=lf_config)
            print(json.dumps({"group": group, "case": case["id"], "stop": row["stop_reason"],
                              "usage": ledger.summary()["total"]}), flush=True)
            if row["error"] or ledger.unknown_usage_calls or ledger.stop_reason:
                break
    finally:
        write_json(root / "usage.json", ledger.summary())
        await snapshot.provider.aclose()


def score(root: Path, annotations: Path, output: Path | None = None):
    """完整答案/run/case/group绑定后分别计算两种配对，不给未运行题补零。"""
    output = output or root
    output.mkdir(parents=True, exist_ok=True)
    labels = json.loads(annotations.read_text(encoding="utf-8"))
    if len({a["run_id"] for a in labels}) != len(labels):
        raise ValueError("duplicate annotation run")
    rows = []
    cases = {c["id"]: c for c in json.loads((root / "cases.json").read_text(encoding="utf-8"))}
    references = {r["id"]: r for r in json.loads((root / "grading-only.json").read_text(encoding="utf-8"))["tools"]}
    for path in sorted(root.glob("runs/*/result.json")):
        row = json.loads(path.read_text(encoding="utf-8"))
        row["comparison_group"] = path.parent.name.split("-")[0]
        row["answered"] = answer_available(row)
        if not row["answered"] and row.get("answer") is not None:
            row["diagnostic_content"] = row["answer"]
            row["answer"] = None
        row["completed"] = row.get("completed", row.get("stop_reason", "completed") == "completed" and not row.get("error"))
        if cases[row["case"]]["condition"] == "bfcl":
            # 旧扁平轨迹无法重建首次响应；失败或预算收尾也不能当作空调用成功。
            responses = row.get("responses", [])
            first = responses[0] if responses else None
            row["first_response_ast"] = None
            if first and not first.get("finalizing") and first.get("finish_reason") not in {None, "error"} and not first.get("error") and first.get("tool_calls") is not None:
                row["first_response_ast"] = official_ast(root, cases[row["case"]], first["tool_calls"], references.get(row["case"], {}))
                row["verdict"] = row["first_response_ast"]["valid"]
        elif row["answered"]:
            label = next((a for a in labels if a["run_id"] == row["run_id"]), None)
            if label:
                if any(label[k] != row[k] for k in ("case", "group", "answer", "comparison_group")) or not label.get("basis") or type(label.get("correct")) is not bool:
                    raise ValueError("annotation binding or verdict invalid")
                row["verdict"] = label["correct"]
        rows.append(row)
    metrics = {"N_plan": 14, "N_attempt": sum(r["usage"]["total"]["calls"] > 0 for r in rows), "N_completed": sum(r["completed"] for r in rows),
               "N_judged": sum("verdict" in r for r in rows), "N_answered": sum(r["answered"] for r in rows), "coverage": sum(r["answered"] for r in rows)/14,
               "execution_success_rate": None, "final_state": None, "retrieval_recall": None,
               "pairs": {}, "groups": {}}
    metrics["infrastructure_stopped"] = sum(r.get("error") is not None for r in rows)
    metrics["model_incorrect_judged"] = sum(r.get("verdict") is False for r in rows)
    metrics["model_logical_requests"] = sum(r["usage"]["total"]["calls"] for r in rows)
    # 本批明确单次尝试；预算准入拒绝没有网络请求，不计入尝试。
    metrics["actual_network_attempts"] = metrics["model_logical_requests"]
    for category in ("memory", "tools"):
        subset = [r for r in rows if (cases[r["case"]]["condition"] == "bfcl") == (category == "tools")]
        for group in ("A0", "A1", "B1"):
            group_rows = [r for r in subset if r["comparison_group"] == group]
            judged = [r for r in group_rows if "verdict" in r]
            metrics["groups"][category + ":" + group] = {"attempted": sum(r["usage"]["total"]["calls"] > 0 for r in group_rows),
                "completed": sum(r["completed"] for r in group_rows), "answered": sum(r["answered"] for r in group_rows), "judged": len(judged),
                "planned": 2 if category == "memory" else 0 if group == "B1" else 4,
                "correct": sum(r["verdict"] for r in judged) if judged else None, "rate": sum(r["verdict"] for r in judged)/len(judged) if judged else None}
        for left, right in (("A0", "A1"), ("A1", "B1")):
            paired = []
            for cid in cases:
                p = {r["comparison_group"]: r["verdict"] for r in subset if r["case"] == cid and "verdict" in r}
                if left in p and right in p:
                    paired.append((p[left], p[right]))
            metrics["pairs"][category + ":" + left + "->" + right] = {"denominator": len(paired),
                "improved": sum(not a and b for a,b in paired), "regressed": sum(a and not b for a,b in paired),
                "ties": sum(a == b for a,b in paired)}
    write_json(output / "scored-results.json", rows)
    write_json(output / "metrics.json", metrics)


def main():
    """准备、运行和评分均显式调用；评分不读取 Provider 配置。"""
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("command", choices=["prepare", "run", "score"])
    p.add_argument("--root", type=Path, required=True)
    p.add_argument("--data", type=Path)
    p.add_argument("--group", choices=["A0", "A1", "B1"])
    p.add_argument("--config", type=Path)
    p.add_argument("--phase", choices=["run", "prepare", "resume"], default="run")
    p.add_argument("--cases", nargs="+")
    p.add_argument("--annotations", type=Path)
    p.add_argument("--output", type=Path, help="离线评分独立输出目录")
    a = p.parse_args()
    if a.command == "prepare":
        prepare(a.root, a.data)
    elif a.command == "score":
        score(a.root, a.annotations, a.output)
    else:
        asyncio.run(run(a.root, a.group, a.config, a.phase, a.cases))


if __name__ == "__main__":
    main()

