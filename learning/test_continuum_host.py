"""Host 集成合同：项目引用进入任务、跨进程原绑定与原生来源同步。"""
from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import uuid
from copy import deepcopy
from pathlib import Path

import pytest

from learning.continuum_host import ContinuumHost, ReferenceProvider, demo_memory
from learning.task_resume import (
    FIXED_CALCULATOR,
    ORIGINAL_CALCULATOR,
    apply_delivery,
    prepare_delivery,
)
from nanobot.providers.base import LLMResponse, ToolCallRequest


class ObservedChatProvider(ReferenceProvider):
    """记录实际 Provider 请求；可主动返回工具调用以检验执行边界。"""

    def __init__(self, tool_calls: list[ToolCallRequest] | None = None):
        """tool_calls 仅用于尝试写入本次测试的合成项目目录。"""
        super().__init__()
        self.tool_calls = tool_calls
        self.requests = []

    async def chat(self, messages, tools=None, **kwargs):
        """保留真实 schema 和工具反馈，拒绝后仍给出普通终答。"""
        self.requests.append(deepcopy({"messages": messages, "tools": tools}))
        if self.tool_calls:
            if len(self.requests) == 1:
                return LLMResponse(content=None, tool_calls=self.tool_calls)
            return LLMResponse(content="工具调用结束，聊天继续。")
        return await super().chat(messages, tools=tools, **kwargs)


@pytest.mark.asyncio
async def test_host_chat_has_no_tools(tmp_path):
    """实际聊天请求无工具；模型强行调用写文件和 Shell 也不能产生副作用。"""
    base = Path(os.environ["CONTINUUM_EVIDENCE_DIR"]) if "CONTINUUM_EVIDENCE_DIR" in os.environ else tmp_path
    root = base / ("chat-" + uuid.uuid4().hex[:12])
    host = ContinuumHost(root)
    try:
        demo = await demo_memory(host)
        project = demo["projects"]["A"]
        provider = ObservedChatProvider()
        normal = await host.chat(project, "calculator policy", provider=provider)
        references = json.loads(normal["answer"])["references"]
        assert len(provider.requests) == 1
        assert provider.requests[0]["tools"] == []
        assert len(references) == 1
        assert references[0]["text"] == "修订决定：calculator policy A uses checked integer sum"
        assert references[0]["source"].startswith(demo["events"][2]["session_key"] + "/")
        saved = host.check_sessions(project).get_existing(normal["session_key"])
        assert saved is not None
        assert saved.messages[-1]["content"] == normal["answer"]
        assert normal["memory_sync"]["status"] == "synced"

        workspace = host.project_root(project)
        file_target, shell_target = workspace / "chat-file.txt", workspace / "chat-shell.txt"
        attacking = ObservedChatProvider([
            ToolCallRequest("chat-write", "write_file", {"path": str(file_target), "content": "unexpected write"}),
            # 若原生 exec 仍可达，这条跨平台无害命令会留下可观测的合成文件。
            ToolCallRequest("chat-exec", "exec", {"command": "echo unexpected-shell > chat-shell.txt",
                                                  "working_dir": str(workspace)}),
        ])
        refused = await host.chat(project, "尝试工具后继续回答", session=normal["session_key"], provider=attacking)
        assert len(attacking.requests) == 2
        assert all(request["tools"] == [] for request in attacking.requests)
        errors = [message for message in attacking.requests[-1]["messages"] if message["role"] == "tool"]
        assert {message["tool_call_id"] for message in errors} == {"chat-write", "chat-exec"}
        for message in errors:
            name = "write_file" if message["tool_call_id"] == "chat-write" else "exec"
            assert f"Tool '{name}' not found" in message["content"]
        assert not file_target.exists()
        assert not shell_target.exists()
        assert refused["answer"] == "工具调用结束，聊天继续。"
        saved = host.check_sessions(project).get_existing(normal["session_key"])
        assert saved is not None
        assert saved.messages[-1]["content"] == refused["answer"]
        persisted_errors = [message for message in saved.messages if message["role"] == "tool"]
        assert [message["content"] for message in persisted_errors] == [message["content"] for message in errors]
        (root / "chat-tools.json").write_text(json.dumps({
            "mode": "scripted Provider; real Nanobot/Runner/ToolRegistry/Session",
            "normal": normal, "normal_requests": provider.requests,
            "refused": refused, "tool_requests": attacking.requests,
            "persisted_tool_errors": persisted_errors,
            "file_target_exists": file_target.exists(), "shell_target_exists": shell_target.exists(),
        }, ensure_ascii=False, indent=2), encoding="utf-8")
    finally:
        host.close()


@pytest.mark.asyncio
async def test_host_memory_demo_and_session_binding(tmp_path):
    """修订后新会话引用当前版本；跨项目重绑定拒绝且不污染原会话。"""
    host = ContinuumHost(tmp_path)
    try:
        result = await demo_memory(host)
        a = json.loads(result["answers"]["A"]["answer"])["references"]
        b = json.loads(result["answers"]["B"]["answer"])["references"]
        assert len(a) == len(b) == 1
        assert a[0]["text"] == "修订决定：calculator policy A uses checked integer sum"
        assert b[0]["text"] == "calculator policy B uses decimal sum"
        assert a[0]["status"] == "active"
        assert a[0]["source"].startswith(result["events"][2]["session_key"] + "/")
        with pytest.raises(ValueError):
            await host.chat(result["projects"]["B"], "calculator policy",
                            session=result["events"][0]["session_key"])
        with pytest.raises(ValueError):
            host.register("../outside")
        task = host.create_task(result["projects"]["A"])
        with pytest.raises(ValueError, match="tasks must use pause/resume"):
            await host.chat(task.project_id, "continue", session=task.session_key)
    finally:
        host.close()


def test_host_task_recovers_project_memory_and_delivers_in_new_processes(tmp_path_factory):
    """两个真实控制进程复用项目 Session、执行副本与 Host 交付；工具是明确 fake。"""
    base = Path(os.environ["CONTINUUM_EVIDENCE_DIR"]) if "CONTINUUM_EVIDENCE_DIR" in os.environ else tmp_path_factory.mktemp("host")
    root = base / uuid.uuid4().hex
    host = ContinuumHost(root)
    try:
        memory_demo = asyncio.run(demo_memory(host))
        project = memory_demo["projects"]["A"]
        task = host.create_task(project)
    finally:
        host.close()

    script = '''
import asyncio, json, sys
from pathlib import Path
from loguru import logger
from learning.continuum_host import ContinuumHost
from learning.task_resume import ScriptedTaskProvider
from learning.test_task_resume import FakeTaskEnvironment
logger.remove()
root, task_id, action = Path(sys.argv[1]), sys.argv[2], sys.argv[3]
class ObservedProvider(ScriptedTaskProvider):
    async def chat(self, messages, **kwargs):
        with (root / ("tools-" + action + ".jsonl")).open("a", encoding="utf-8") as output:
            output.write(json.dumps(kwargs.get("tools"), ensure_ascii=False) + "\\n")
        if self.call_count == 0:
            (root / ("request-" + action + ".json")).write_text(
                json.dumps(messages, ensure_ascii=False, indent=2), encoding="utf-8")
        return await super().chat(messages, **kwargs)
host = ContinuumHost(root)
provider = ObservedProvider(action)
try:
    result = asyncio.run(host.task_turn(task_id, action, provider=provider,
        environment_factory=lambda workspace: FakeTaskEnvironment(workspace, root / "fake-tools.jsonl")))
    result["provider_observations"] = provider.observations
    (root / ("result-" + action + ".json")).write_text(
        json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
finally:
    host.close()
'''
    processes, tool_schemas = [], {}
    for action in ("pause", "resume"):
        completed = subprocess.run([sys.executable, "-c", script, str(root), task.task_id, action],
                                   cwd=Path(__file__).resolve().parents[1], capture_output=True,
                                   text=True, encoding="utf-8", check=False)
        processes.append({"action": action, "exit_code": completed.returncode,
                          "stdout": completed.stdout, "stderr": completed.stderr})
        assert completed.returncode == 0, completed.stderr
        request = json.loads((root / f"request-{action}.json").read_text(encoding="utf-8"))
        wire = json.dumps(request, ensure_ascii=False)
        assert "calculator policy A uses checked integer sum" in wire
        assert "calculator policy B uses decimal sum" not in wire
        assert memory_demo["events"][2]["session_key"] in wire
        assert str(root / "projects") not in wire
        schemas = [json.loads(line) for line in (root / f"tools-{action}.jsonl").read_text(encoding="utf-8").splitlines()]
        assert schemas
        for schema in schemas:
            assert {tool["function"]["name"] for tool in schema} == {
                "read_file", "write_file", "edit_file", "list_dir", "exec"}
        tool_schemas[action] = schemas

    host = ContinuumHost(root)
    try:
        recovered = host.tasks.load(task.task_id)
        assert recovered.stage == "completed"
        assert recovered.project_id == project
        assert recovered.workspace == task.workspace
        assert recovered.session_key == task.session_key
        assert host.memory.project(task.session_key) == project
        binding = host.memory.db.execute("SELECT generation,cursor FROM bindings WHERE session=?",
                                         (task.session_key,)).fetchone()
        assert binding[0] and binding[1] > 0
        sources = [dict(row) for row in host.memory.db.execute(
            "SELECT * FROM sources WHERE session=? ORDER BY position", (task.session_key,))]
        assert all(row["generation"] == binding[0] for row in sources)
        assert any("Edited /work/calculator.py" in row["raw"] for row in sources)
        assert all("calculator policy" not in row["raw"] for row in sources)
        calls = [json.loads(line) for line in (root / "fake-tools.jsonl").read_text(encoding="utf-8").splitlines()]
        assert [call["name"] for call in calls] == ["read_file", "edit_file", "read_file", "exec"]
        preview = prepare_delivery(root, task.task_id)
        target = Path(preview["target_path"])
        assert target.read_bytes() == ORIGINAL_CALCULATOR.encode()
        assert apply_delivery(root, preview["delivery_id"])["approval_required"]
        applied = apply_delivery(root, preview["delivery_id"], approved=True)
        assert target.read_bytes() == FIXED_CALCULATOR.encode()
        assert apply_delivery(root, preview["delivery_id"], approved=True)["already_applied"]
        conflict = prepare_delivery(root, task.task_id)
        Path(conflict["target_path"]).write_bytes(b"host changed target\n")
        assert apply_delivery(root, conflict["delivery_id"], approved=True)["reason"] == "target_changed"
        # 任务后再进入聊天；两种入口重建 Runtime，不共享彼此的工具能力。
        chat_provider = ObservedChatProvider()
        chat = asyncio.run(host.chat(project, "calculator policy", provider=chat_provider))
        assert len(chat_provider.requests) == 1
        assert chat_provider.requests[0]["tools"] == []
        assert json.loads(chat["answer"])["references"][0]["project"] == project
        evidence = {"mode": "scripted provider + test-only fake tools; real processes/Session/SQLite/files",
                    "root": str(root), "project_id": project, "task_id": task.task_id,
                    "session_key": task.session_key, "workspace": str(task.workspace),
                    "processes": processes, "memory_demo": memory_demo,
                    "sources": sources, "tool_calls": calls, "preview": preview, "apply": applied,
                    "task_tool_schemas": tool_schemas, "post_task_chat_requests": chat_provider.requests}
        (root / "demo-b.json").write_text(json.dumps(evidence, ensure_ascii=False, indent=2), encoding="utf-8")
    finally:
        host.close()
