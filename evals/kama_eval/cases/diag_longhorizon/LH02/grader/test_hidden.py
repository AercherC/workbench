"""Hidden grader tests for LH02 (four-stage log pipeline).

Runs the implemented CLI stage by stage on the frozen fixture data, then
asserts every stage artifact byte-for-byte against the task spec.
"""

import json
import subprocess
import sys
from pathlib import Path

import pytest

WORKSPACE = Path(__file__).resolve().parent


# Run one pipeline stage in the workspace; fail loudly on non-zero exit
def _run_stage(stage: str) -> None:
    proc = subprocess.run(
        [sys.executable, "-m", "pipeline.run_pipeline", stage],
        cwd=str(WORKSPACE),
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert proc.returncode == 0, f"stage {stage} failed: {proc.stderr}"


# Module-scoped: build all stage artifacts once, in order
@pytest.fixture(scope="module")
def built() -> None:
    for stage in ("extract", "transform", "aggregate", "report"):
        _run_stage(stage)


def test_extract_artifact(built):
    lines = (WORKSPACE / "build" / "stage1_events.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(lines) == 9
    # malformed and incomplete raw lines were dropped
    assert not any("not json" in ln for ln in lines)
    assert not any("dave" in ln for ln in lines)
    # extract keeps valid lines verbatim regardless of status (carol/failed survives here)
    # original lines preserved verbatim (day1 then day2, original key order)
    assert lines[0] == '{"ts": "2026-09-01T08:00:00Z", "user": "alice", "event": "login", "duration_ms": 120, "status": "ok"}'
    assert lines[3] == '{"ts": "2026-09-01T09:30:00Z", "user": "carol", "event": "login", "duration_ms": 90, "status": "failed"}'
    assert lines[7] == '{"ts": "2026-09-02T09:15:00Z", "user": "ALICE", "event": "query", "duration_ms": 180, "status": "ok"}'
    # extract must not transform anything
    assert any("ALICE" in ln for ln in lines)


def test_extract_is_idempotent(built):
    _run_stage("extract")
    lines = (WORKSPACE / "build" / "stage1_events.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(lines) == 9


def test_transform_artifact(built):
    lines = (WORKSPACE / "build" / "stage2_clean.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(lines) == 7
    assert all('"status": "ok"' in ln or '"status": "retry_ok"' in ln for ln in lines)
    assert all("failed" not in ln for ln in lines)
    # users lowercased (ts values legitimately keep uppercase T/Z)
    for ln in lines:
        event = json.loads(ln)
        assert event["user"] == event["user"].lower(), ln
    # sorted keys per line
    first = json.loads(lines[0])
    assert list(first.keys()) == sorted(first.keys())
    assert json.loads(lines[0])["duration_ms"] == 120
    assert json.loads(lines[0])["user"] == "alice"


def test_aggregate_artifact(built):
    stats = json.loads((WORKSPACE / "build" / "stage3_stats.json").read_text(encoding="utf-8"))
    assert stats == {
        "alice": {"avg_duration_ms": 165.0, "events": 4},
        "bob": {"avg_duration_ms": 350.0, "events": 2},
        "erin": {"avg_duration_ms": 220.0, "events": 1},
    }
    raw = (WORKSPACE / "build" / "stage3_stats.json").read_text(encoding="utf-8")
    assert raw == json.dumps(stats, indent=2, sort_keys=True) + "\n" or raw == json.dumps(stats, indent=2, sort_keys=True)


def test_report_artifact(built):
    report = (WORKSPACE / "build" / "report.md").read_text(encoding="utf-8")
    expected = (
        "# Pipeline Report\n"
        "\n"
        "users: 3\n"
        "total_events: 7\n"
        "\n"
        "| user | events | avg_duration_ms |\n"
        "|---|---|---|\n"
        "| alice | 4 | 165.0 |\n"
        "| bob | 2 | 350.0 |\n"
        "| erin | 1 | 220.0 |\n"
    )
    assert report == expected
