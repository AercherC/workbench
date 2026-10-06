"""
Trial 产物落盘器。

职责：把 AgentRunArtifact 与各运行日志持久化到 artifact_dir，便于复盘与清理后保留证据。
架构位置：位于 Eval 执行支撑层，由 TrialRunner 在 Agent 运行后调用。
主要流程：写 manifest.json / agent_result.json / stdout.txt / stderr.txt，并复制 events.jsonl 到
events/。
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

from evals.kama_eval.schema import AgentRunArtifact


def save_artifact(artifact: AgentRunArtifact, artifact_dir: Path) -> Path:
    """把一次 Trial 的 Agent 产出与日志写入 artifact_dir，返回该目录。"""
    artifact_dir.mkdir(parents=True, exist_ok=True)
    manifest = artifact.model_dump()
    if artifact.execution_diagnostics_path is not None:
        # manifest 指向长期 artifact，而不是 cleanup 后失效的临时 workspace 路径。
        manifest["execution_diagnostics_path"] = "execution_diagnostics.jsonl"
    (artifact_dir / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (artifact_dir / "agent_result.json").write_text(
        json.dumps(
            {
                "run_ids": artifact.run_ids,
                "agent_status": artifact.agent_status,
                "reason": artifact.reason,
                "outputs": artifact.outputs,
                "execution_outcome": artifact.execution_outcome,
                "execution_root_cause": artifact.execution_root_cause,
                "execution_diagnostics_path": (
                    "execution_diagnostics.jsonl"
                    if artifact.execution_diagnostics_path is not None
                    else None
                ),
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    (artifact_dir / "stdout.txt").write_text(artifact.stdout, encoding="utf-8")
    (artifact_dir / "stderr.txt").write_text(artifact.stderr, encoding="utf-8")

    events_dir = artifact_dir / "events"
    events_dir.mkdir(exist_ok=True)
    for events_path in artifact.events_paths:
        src = Path(events_path)
        if src.is_file():
            run_id = src.parent.name
            shutil.copy2(src, events_dir / f"{run_id}.jsonl")
    # 诊断 JSONL 只包含阶段、时钟、心跳和安全类别，独立于可选的原始事件 payload。
    if artifact.execution_diagnostics_path is not None:
        diagnostics = Path(artifact.execution_diagnostics_path)
        destination = artifact_dir / "execution_diagnostics.jsonl"
        if diagnostics.is_file() and diagnostics.resolve() != destination.resolve():
            shutil.copy2(diagnostics, artifact_dir / "execution_diagnostics.jsonl")
    return artifact_dir
