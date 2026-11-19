"""固定题本的确定性检索评测；不调用模型，不把检索结果称为 QA 成绩。"""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path

from learning.project_memory import Candidate, MemoryDB

FIXTURE = Path(__file__).with_name("memory_dev.json")


def seed(db: MemoryDB, root: Path) -> tuple[dict, dict, dict]:
    """按人工时间线写入证据；gold 完全读取独立题本，不由检索实现生成。"""
    fixture = json.loads(FIXTURE.read_text(encoding="utf-8"))
    projects = {p: db.register(root / p) for p in ("A", "B")}
    sources = {}
    for event in fixture["timeline"]:
        db.bind(event["session"], projects[event["project"]])
        candidate = Candidate(event["key"], event["kind"], event["text"], event["raw"],
                              event["effective"], event.get("revision", False), event.get("shared", False))
        db.record(event["session"], event["position"], "user", event["raw"], event["observed"],
                  [candidate], approved=True)
        sources[f'{event["session"]}/{event["position"]}'] = event["id"]
    for p, identity in projects.items():
        db.bind(f"query-{p}", identity)
    return fixture, projects, sources


def evaluate(db: MemoryDB, fixture: dict, projects: dict, sources: dict) -> dict:
    """逐来源计算 Recall/nDCG；版本/来源/冲突/缺失使用各自适用分母。"""
    details = []
    recalls, ndcgs = [], []
    counts = {name: {"correct": 0, "applicable": 0} for name in
              ("version", "source_support", "conflict", "missing")}
    mixed_records = mixed_queries = 0
    for q in fixture["queries"]:
        rows = db.retrieve(f'query-{q["project"]}', q["query"], at=q["at"])
        actual = [sources[r["source"]] for r in rows]
        gold = q["gold"]
        relevant = [r for r in rows if sources[r["source"]] in gold]
        # 不只检查标签：每个 gold 的实际文本和原始 quote 都必须支撑人工预期事实。
        supported = bool(relevant) and all(any(fact in r["text"] and fact in r["raw"]
                                             and r["quote"] in r["raw"]
                                             and q["gold_evidence"][sources[r["source"]]] == r["raw"]
                                             for r in relevant)
                                        for fact in q["facts"])
        if gold:
            recall = len(set(actual) & set(gold)) / len(gold)
            gains = [gold.get(identity, 0) for identity in actual]
            dcg = sum((2 ** g - 1) / math.log2(i + 2) for i, g in enumerate(gains))
            ideal = sum((2 ** g - 1) / math.log2(i + 2)
                        for i, g in enumerate(sorted(gold.values(), reverse=True)[:5]))
            recalls.append(recall)
            ndcgs.append(dcg / ideal)
            counts["source_support"]["applicable"] += 1
            counts["source_support"]["correct"] += int(supported)
        else:
            recall = None
        category = q["category"]
        correct = set(gold).issubset(actual) and supported
        if category in {"version", "conflict", "missing"}:
            if category == "missing":
                correct = not rows
            elif category == "version":
                correct = correct and set(actual) == set(gold)
            else:
                correct = correct and all(r["status"] == "conflict" for r in relevant)
            counts[category]["applicable"] += 1
            counts[category]["correct"] += int(correct)
        mixed = sum(r["project"] not in {projects[q["project"]], "global"} for r in rows)
        mixed_records += mixed
        mixed_queries += int(mixed > 0)
        details.append({"id": q["id"], "retrieved": actual, "gold": gold,
                        "facts_supported": supported if gold else None,
                        "recall_at_5": recall, "behavior_correct": correct,
                        "forbidden_sources": [s for s in actual if s not in q["allowed_sources"]],
                        "records": rows})
    return {"mode": "deterministic retrieval; no model QA", "queries": len(details),
            "answerable": len(recalls), "recall_at_5": sum(recalls) / len(recalls),
            "ndcg_at_5": sum(ndcgs) / len(ndcgs), "contracts": counts,
            "mixed_records": mixed_records, "mixed_queries": mixed_queries,
            "retrieved_records": sum(len(d["retrieved"]) for d in details), "details": details}


def main() -> None:
    """结果写入指定仓库外目录；已有库复用幂等来源，保留原始逐题结果。"""
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    db = MemoryDB(args.output / "memory.sqlite")
    fixture, projects, sources = seed(db, args.output / "projects")
    result = evaluate(db, fixture, projects, sources)
    (args.output / "retrieval.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    db.close()
    print(json.dumps({k: v for k, v in result.items() if k != "details"}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
