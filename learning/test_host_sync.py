"""记忆索引与执行进度解耦、稳定项目 Session 及旧布局兼容的定向回归。"""
from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import uuid
from datetime import datetime
from pathlib import Path

import pytest

from learning.continuum_host import ContinuumHost
from learning.memory_extraction import ProviderExtractor, Review
from learning.project_memory_runtime import ProjectRuntime
from learning.task_resume import ScriptedTaskProvider
from learning.test_project_memory import ScriptProvider
from learning.test_task_resume import FakeTaskEnvironment
from nanobot import Nanobot
from nanobot.agent.loop import AgentLoop
from nanobot.agent.tools.registry import ToolRegistry
from nanobot.bus import MessageBus
from nanobot.providers.base import LLMResponse
from nanobot.session.manager import SessionManager


class ToolEvidenceExtractor(ScriptProvider):
    """只为实际 edit 结果提候选；可持续失败，不调用真实模型。"""

    def __init__(self, *, failing: bool = False):
        super().__init__()
        self.failing = failing

    async def chat(self, messages, **kwargs):
        if self.failing:
            raise RuntimeError("synthetic extraction unavailable")
        evidence = json.loads(messages[-1]["content"])
        raw = evidence["raw"]
        candidates = []
        if raw.startswith("Edited /work/calculator.py"):
            candidates.append(dict(kind="fact", text=raw, quote=raw, source=evidence["source"],
                                   key_proposal="edited", effective=None, revision=False, shared=False))
        return LLMResponse(content=json.dumps({"candidates": candidates}))


def run_child(root: Path, task_id: str, action: str, *, failing: bool) -> dict:
    """每个 turn 使用独立控制进程，保留失败状态、代际与实际工具日志。"""
    script = '''
import asyncio, json, sys
from pathlib import Path
from loguru import logger
from learning.continuum_host import ContinuumHost
from learning.memory_extraction import ProviderExtractor
from learning.test_host_sync import ToolEvidenceExtractor
from learning.test_task_resume import FakeTaskEnvironment
logger.remove()
root, task_id, action = Path(sys.argv[1]), sys.argv[2], sys.argv[3]
host = ContinuumHost(root)
try:
    result = asyncio.run(host.task_turn(task_id, action,
        extractor=ProviderExtractor(ToolEvidenceExtractor(failing=sys.argv[4] == "True")),
        environment_factory=lambda workspace: FakeTaskEnvironment(workspace, root / (task_id + ".tools"))))
    task = host.tasks.load(task_id)
    session = host.check_sessions(task.project_id).get_existing(task.session_key)
    result["session_generation"] = session.generation
    (root / (task_id + "-" + action + ".json")).write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
finally:
    host.close()
'''
    process = subprocess.run([sys.executable, "-c", script, str(root), task_id, action, str(failing)],
                             cwd=Path(__file__).resolve().parents[1], capture_output=True,
                             text=True, encoding="utf-8", check=False)
    assert process.returncode == 0, process.stderr
    return json.loads((root / f"{task_id}-{action}.json").read_text(encoding="utf-8"))


def evidence_root(tmp_path_factory, name: str) -> Path:
    """保留短测试目录；显式证据根下每次用独立 ID，不覆盖旧结果。"""
    root = Path(os.environ["CONTINUUM_EVIDENCE_DIR"]) if "CONTINUUM_EVIDENCE_DIR" in os.environ else tmp_path_factory.mktemp("sync")
    return root / (name + "-" + uuid.uuid4().hex)


def test_failed_extraction_keeps_task_progress_and_drains_across_project_entrypoints(tmp_path_factory):
    """真实待办横跨聊天和两任务；默认来源入口保留失败抽取合同，显式恢复消费幂等。"""
    root = evidence_root(tmp_path_factory, "pending")
    host = ContinuumHost(root)
    try:
        project = host.register("A")
        other = host.register("B")
        chat = asyncio.run(host.chat(project, "项目记录", extractor=ProviderExtractor(ToolEvidenceExtractor(failing=True))))
        assert chat["memory_sync"]["status"] == "pending"
        first, second = host.create_task(project), host.create_task(project)
    finally:
        host.close()

    paused = run_child(root, first.task_id, "pause", failing=True)
    resumed = run_child(root, first.task_id, "resume", failing=True)
    second_paused = run_child(root, second.task_id, "pause", failing=True)
    assert paused["stage"] == "paused" and paused["turn_count"] == 1
    assert paused["last_completed_step"]["tool_name"] == "edit_file"
    assert resumed["stage"] == "completed" and resumed["turn_count"] == 2
    assert paused["session_generation"] == resumed["session_generation"]
    for result in (paused, resumed, second_paused):
        assert result["memory_sync"]["status"] == "pending"
        assert "synthetic extraction unavailable" in str(result["memory_sync"]["errors"])
        assert "persisted session missing" not in str(result["memory_sync"])
    calls = [json.loads(line)["name"] for line in (root / (first.task_id + ".tools")).read_text().splitlines()]
    assert calls == ["read_file", "edit_file", "read_file", "exec"]

    host = ContinuumHost(root)
    try:
        original_keys = {chat["session_key"], first.session_key, second.session_key}
        no_extract = asyncio.run(host.chat(project, "只读引用"))
        assert no_extract["memory_sync"]["status"] == "pending"
        assert set(no_extract["memory_sync"]["pending_sessions"]) == original_keys
        assert "requires provider extractor" in str(no_extract["memory_sync"]["errors"])
        bindings = [tuple(r) for r in host.memory.db.execute(
            "SELECT session,generation,cursor FROM bindings WHERE session IN (?,?,?)", tuple(original_keys))]
        assert all(row[2] == 0 for row in bindings)
        assert asyncio.run(host.chat(other, "另一项目"))["memory_sync"]["status"] == "synced"
        other_manager = host.check_sessions(other)
        assert other_manager.get_existing(first.session_key) is None
        manager = host.check_sessions(project)
        assert manager.get_existing(first.session_key).generation == paused["session_generation"]
        assert manager.get_existing(second.session_key).generation == second_paused["session_generation"]
        assert first.workspace != second.workspace != host.project_root(project)

        recovered = asyncio.run(host.chat(project, "恢复索引", extractor=ProviderExtractor(ToolEvidenceExtractor())))
        assert recovered["memory_sync"] == {"status": "synced", "pending_sessions": [], "errors": {}}
        for proposal in Review(host.memory).list():
            Review(host.memory).decide(proposal["id"], approve=True, fact_key="completed-edit")
        assert host.memory.db.execute("SELECT count(*) FROM memories").fetchone()[0] == 2
        sources_before = [tuple(r) for r in host.memory.db.execute(
            "SELECT id,generation,raw FROM sources WHERE session IN (?,?) ORDER BY id", (first.session_key, second.session_key))]
        asyncio.run(host.chat(project, "再次同步", extractor=ProviderExtractor(ToolEvidenceExtractor())))
        sources_after = [tuple(r) for r in host.memory.db.execute(
            "SELECT id,generation,raw FROM sources WHERE session IN (?,?) ORDER BY id", (first.session_key, second.session_key))]
        assert sources_before == sources_after
        assert host.memory.db.execute("SELECT count(*) FROM memories").fetchone()[0] == 2
        for task in (first, second):
            session = manager.get_existing(task.session_key)
            row = host.memory.db.execute("SELECT generation,cursor FROM bindings WHERE session=?", (task.session_key,)).fetchone()
            assert tuple(row) == (session.generation, len(session.messages))
        (root / "evidence.json").write_text(json.dumps({"paused": paused, "resumed": resumed,
            "second_paused": second_paused, "default_entry": no_extract, "recovered": recovered,
            "retained_sources": sources_after}, ensure_ascii=False, indent=2), encoding="utf-8")
    finally:
        host.close()


def test_legacy_paused_task_migrates_without_rebinding_or_losing_sources(tmp_path_factory):
    """用原生旧 workspace namespace 生成真实 paused 任务，再显式迁移并跨进程恢复。"""
    root = evidence_root(tmp_path_factory, "legacy")
    host = ContinuumHost(root)
    project = host.register("A")
    task = host.create_task(project)
    old_manager = SessionManager(task.workspace, sessions_root=root / "sessions" / project)

    async def old_pause():
        bot = Nanobot(AgentLoop(bus=MessageBus(), provider=ScriptedTaskProvider("pause"),
            workspace=task.workspace, session_manager=old_manager, max_iterations=3,
            restrict_to_workspace=True, tool_registry=ToolRegistry()))
        environment = FakeTaskEnvironment(task.workspace, root / (task.task_id + ".tools"))
        remove = bot.runtime.on_session_turn_persisted(lambda event: host.memory.enqueue(event.context.session_key))
        try:
            await environment.start()
            environment.install(bot)
            result = await bot.run(task.goal, session_key=task.session_key)
            assert not result.error
            # 与真实 ProjectRuntime.sync 一致，来源采用移除可信注入的公开视图。
            return await bot.sessions.get(task.session_key)
        finally:
            remove()
            await bot.aclose()
            await environment.aclose()

    try:
        snapshot = asyncio.run(old_pause())
        edit = next(m for m in snapshot.messages if m.get("name") == "edit_file" and m["role"] == "tool")
        host.tasks.finish_turn(task.task_id, expected_stage="ready", next_stage="paused",
                               step={"turn": 1, "tool_name": "edit_file", "tool_result": edit["content"]})
        # 从实际旧 Session 的首条消息保存已消费前缀，验证迁移不重建来源或游标。
        first_message = snapshot.messages[0]
        host.memory.sync_cursor(task.session_key, snapshot.generation, snapshot.messages)
        host.memory.record(task.session_key, 0, first_message["role"], first_message["content"],
            datetime.fromisoformat(first_message["timestamp"]).astimezone().isoformat(), [], generation=snapshot.generation)
        source_id = host.memory.db.execute("SELECT id FROM sources WHERE session=?", (task.session_key,)).fetchone()[0]
        with pytest.raises(ValueError, match="requires migrate-sessions"):
            asyncio.run(host.task_turn(task.task_id, "resume",
                environment_factory=lambda workspace: FakeTaskEnvironment(workspace, root / "should-not-run.tools")))
        assert not (root / "should-not-run.tools").exists()
        migrated = host.migrate_sessions(project)
        assert migrated["migrated_sessions"] == [task.session_key]
        assert host.migrate_sessions(project)["migrated_sessions"] == []
        current = host.check_sessions(project).get_existing(task.session_key)
        assert current.generation == snapshot.generation
        assert current.messages == old_manager.get_existing(task.session_key).messages
        assert tuple(host.memory.db.execute("SELECT generation,cursor FROM bindings WHERE session=?",
                                            (task.session_key,)).fetchone()) == (snapshot.generation, 1)
    finally:
        host.close()

    result = run_child(root, task.task_id, "resume", failing=False)
    assert result["stage"] == "completed"
    assert result["session_generation"] == snapshot.generation
    assert result["memory_sync"]["status"] == "synced"
    host = ContinuumHost(root)
    try:
        assert host.memory.db.execute("SELECT count(*) FROM sources WHERE id=?", (source_id,)).fetchone()[0] == 1
        assert host.memory.project(task.session_key) == project
        assert old_manager.get_existing(task.session_key).messages == current.messages
        calls = [json.loads(line)["name"] for line in (root / (task.task_id + ".tools")).read_text().splitlines()]
        assert calls == ["read_file", "edit_file", "read_file", "exec"]
        runtime = ProjectRuntime(host.memory, project, ScriptProvider(), None)
        try:
            with pytest.raises(ValueError, match="task sessions require"):
                asyncio.run(runtime.run(task.session_key, "绕过任务入口"))
        finally:
            asyncio.run(runtime.close())
        (root / "evidence.json").write_text(json.dumps({"migration": migrated, "result": result,
            "retained_source": source_id, "generation": snapshot.generation}, ensure_ascii=False, indent=2), encoding="utf-8")
    finally:
        host.close()
