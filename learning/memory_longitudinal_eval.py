"""独立纵向题本评分：结构化证据可计算，语义答案须外部标注。"""

from __future__ import annotations

from collections import Counter
from typing import Any


def _rate(correct: int, applicable: int) -> float | None:
    return correct / applicable if applicable else None


def score_longitudinal(
    fixture: dict[str, Any],
    run: dict[str, Any],
    *,
    answer_annotations: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """接收逐题检索、候选／审核及答案；脚本回答未标注时保持 QA 为 N/A。"""
    aliases = run.get("source_events", {})
    event_for_source = {
        value["source"]: event_id
        for event_id, value in aliases.items()
        if isinstance(value, dict) and isinstance(value.get("source"), str)
    }
    query_events = {
        event.get("id"): event
        for event in run.get("events", [])
        if isinstance(event.get("id"), str) and "query" in event
    }
    annotations = answer_annotations or {}
    answerable_recalls: list[float] = []
    versions = [0, 0]
    conflicts = [0, 0]
    missing = [0, 0]
    supported = [0, 0]
    qa = [0, 0]
    abstention = [0, 0]
    answer_conflict = [0, 0]
    citation_support = [0, 0]
    expired_misuse = [0, 0]
    details: list[dict[str, Any]] = []

    for query in fixture.get("queries", []):
        query_id = query["id"]
        event = query_events.get(query_id, {})
        retrieval = event.get("retrieval")
        rows = retrieval[:5] if isinstance(retrieval, list) else None
        actual_events = (
            [event_for_source.get(row.get("source"), "unmapped") for row in rows]
            if rows is not None else None
        )
        expected = query.get("gold_sources", [])
        retrieved = set(actual_events or [])
        evidence_recall = None
        if rows is not None and expected:
            evidence_recall = len(set(expected) & retrieved) / len(set(expected))
            answerable_recalls.append(evidence_recall)

        behavior: bool | None = None
        category = query.get("category")
        if rows is not None and category in {"current", "historical"}:
            behavior = set(expected) == retrieved and all(row.get("status") == "active" for row in rows)
            versions[1] += 1
            versions[0] += int(behavior)
        elif rows is not None and category == "conflict":
            behavior = set(expected) == retrieved and all(row.get("status") == "conflict" for row in rows)
            conflicts[1] += 1
            conflicts[0] += int(behavior)
        elif rows is not None and category == "missing":
            behavior = not rows
            missing[1] += 1
            missing[0] += int(behavior)

        fact_list = query.get("gold_facts", [])
        evidence_supported = None
        if rows is not None and expected:
            relevant = [row for row in rows if event_for_source.get(row.get("source")) in expected]
            evidence_supported = all(any(
                fact in str(row.get("text", ""))
                and fact in str(row.get("raw", ""))
                and str(row.get("quote", "")) in str(row.get("raw", ""))
                for row in relevant
            ) for fact in fact_list)
            supported[1] += 1
            supported[0] += int(evidence_supported)

        annotation = annotations.get(query_id)
        if annotation is not None:
            correct = annotation.get("correct")
            if isinstance(correct, bool):
                qa[1] += 1
                qa[0] += int(correct)
            abstained = annotation.get("abstained")
            if isinstance(abstained, bool) and isinstance(query.get("expect_abstention"), bool):
                abstention[1] += 1
                abstention[0] += int(abstained == query["expect_abstention"])
            conflict_ack = annotation.get("conflict_acknowledged")
            if isinstance(conflict_ack, bool) and isinstance(query.get("expect_conflict"), bool):
                answer_conflict[1] += 1
                answer_conflict[0] += int(conflict_ack == query["expect_conflict"])
            cited = annotation.get("cited_sources")
            if isinstance(cited, list) and rows is not None and expected:
                cited_rows = [row for row in rows if event_for_source.get(row.get("source")) in cited]
                citation_ok = bool(cited) and set(cited).issubset(retrieved) and all(
                    any(fact in str(row.get("text", ""))
                        and fact in str(row.get("raw", ""))
                        and str(row.get("quote", "")) in str(row.get("raw", ""))
                        for row in cited_rows)
                    for fact in fact_list
                )
                citation_support[1] += 1
                citation_support[0] += int(citation_ok)
            used = annotation.get("used_sources")
            if category == "current" and isinstance(used, list):
                expired_misuse[1] += 1
                expired = set(query.get("expired_sources", []))
                expired_misuse[0] += int(bool(expired.intersection(used)))

        details.append({
            "id": query_id,
            "category": category,
            "retrieved_sources": actual_events,
            "gold_sources": expected,
            "evidence_recall_at_5": evidence_recall,
            "evidence_source_support": evidence_supported,
            "evidence_behavior_correct": behavior,
            "scripted_answer": event.get("answer"),
            "answer_annotation": annotation,
        })

    proposal_counts = Counter(item.get("status", "unknown") for item in run.get("proposals", []))
    review_seconds = sum(float(item.get("elapsed_seconds", 0)) for item in run.get("reviews", []))
    return {
        "mode": "scripted evidence rehearsal; semantic QA N/A without external answer annotations",
        "retrieval": {
            "answerable_queries": len(answerable_recalls),
            "evidence_recall_at_5": sum(answerable_recalls) / len(answerable_recalls)
            if answerable_recalls else None,
            "version_selection": {"correct": versions[0], "applicable": versions[1], "rate": _rate(*versions)},
            "conflict_behavior": {"correct": conflicts[0], "applicable": conflicts[1], "rate": _rate(*conflicts)},
            "missing_behavior": {"correct": missing[0], "applicable": missing[1], "rate": _rate(*missing)},
            "source_support": {"correct": supported[0], "applicable": supported[1], "rate": _rate(*supported)},
        },
        "answers": {
            "qa_accuracy": {"correct": qa[0], "applicable": qa[1], "rate": _rate(*qa)},
            "abstention_accuracy": {"correct": abstention[0], "applicable": abstention[1], "rate": _rate(*abstention)},
            "conflict_acknowledgement": {"correct": answer_conflict[0], "applicable": answer_conflict[1], "rate": _rate(*answer_conflict)},
            "citation_support": {"correct": citation_support[0], "applicable": citation_support[1], "rate": _rate(*citation_support)},
            "expired_fact_misuse": {"count": expired_misuse[0], "applicable_answers": expired_misuse[1], "rate": _rate(*expired_misuse)},
        },
        "candidate_review": {
            "proposal_status_counts": dict(proposal_counts),
            "review_count": len(run.get("reviews", [])),
            "scripted_review_elapsed_seconds_not_human_time": review_seconds,
            "semantic_extraction_precision": None,
        },
        "details": details,
    }
