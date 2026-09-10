"""
Recorder 自测：落盘 manifest/agent_result/stdout/stderr 并复制 events。
"""

import json

from evals.kama_eval.recorder import save_artifact
from evals.kama_eval.schema import AgentRunArtifact


def test_save_artifact_writes_and_copies_events(tmp_path):
    ev = tmp_path / "src_events" / "run1" / "events.jsonl"
    ev.parent.mkdir(parents=True)
    ev.write_text('{"type":"x"}\n', encoding="utf-8")
    art = AgentRunArtifact(
        run_ids=["run1"], agent_status="success", outputs=["hi"],
        events_paths=[str(ev)], workspace=str(tmp_path),
    )
    out = tmp_path / "art"
    save_artifact(art, out)
    assert (out / "manifest.json").is_file()
    assert (out / "agent_result.json").is_file()
    assert (out / "stdout.txt").is_file()
    assert (out / "stderr.txt").is_file()
    assert (out / "events" / "run1.jsonl").is_file()


def test_save_artifact_manifest_includes_runtime_metadata(tmp_path):
    """manifest.json 应携带运行时元数据（可复现性），且绝不包含完整 PATH。"""
    art = AgentRunArtifact(
        run_ids=["run1"],
        agent_status="success",
        outputs=["hi"],
        workspace=str(tmp_path),
        runtime={
            "python_executable": "C:/py/python.exe",
            "python_version": "3.13.2",
            "platform": "Windows-11",
            "environment_type": "local",
            "git_available": True,
            "git_commit": "abc123",
            "git_dirty": False,
            "model": "claude-sonnet-4-5",
            "case_id": "E02",
            "case_version": "1",
            "config_hash": "0123456789abcdef",
        },
    )
    out = tmp_path / "art"
    save_artifact(art, out)
    manifest = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
    runtime = manifest["runtime"]
    assert runtime["python_version"] == "3.13.2"
    assert runtime["environment_type"] == "local"
    assert runtime["git_available"] is True
    assert runtime["git_dirty"] is False
    assert runtime["model"] == "claude-sonnet-4-5"
    assert runtime["case_id"] == "E02"
    assert runtime["config_hash"]
    # 固定字段白名单：禁止把完整 PATH / 环境变量泄露进 manifest
    assert set(runtime) == {
        "python_executable", "python_version", "platform", "environment_type",
        "git_available", "git_commit", "git_dirty", "model", "case_id",
        "case_version", "config_hash",
    }
    assert "PATH" not in (out / "manifest.json").read_text(encoding="utf-8")
