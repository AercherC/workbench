"""M2/M3 合成闭环回归：跨进程恢复、真实验证绑定与 Host 单文件交付。"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import uuid
from pathlib import Path

import pytest

from learning.task_environment import TaskEnvironment
from learning.task_resume import (
    FIXED_CALCULATOR,
    ORIGINAL_CALCULATOR,
    ScriptedTaskProvider,
    TaskStore,
    apply_delivery,
    prepare_delivery,
    preview_delivery,
    run_task_turn,
)
from nanobot.agent.tools.base import ToolResult
from nanobot.providers.base import LLMResponse, ToolCallRequest
from nanobot.session.manager import SessionManager


class FakeTaskEnvironment(TaskEnvironment):
    """仅供此回归注入的本机工具替身，拒绝访问合成目录以外路径。"""

    def __init__(self, workspace: Path, call_log: Path):
        """绑定这次测试唯一生成的工作区与工作区外工具日志。"""
        super().__init__(workspace, "test-only-no-docker")
        self.call_log = call_log

    async def start(self) -> None:
        """fake backend 不创建容器；运行时只向当前合成目录开放工具。"""
        self.active = True

    async def call(self, name: str, arguments: dict) -> ToolResult:
        """复用 task-docker-v2 的 ToolRegistry，只执行白名单文件操作和测试命令。"""
        if not self.active:
            raise RuntimeError("test fake environment is closed")
        if name == "exec":
            if arguments.get("command") != "python -m unittest -q":
                raise ValueError("test fake only allows the synthetic project's unit test command")
            cwd = self._resolve(arguments.get("working_dir", "/work"))
            completed = subprocess.run(
                [sys.executable, "-m", "unittest", "-q"],
                cwd=cwd,
                capture_output=True,
                text=True,
                check=False,
            )
            output = completed.stdout + completed.stderr
            result = ToolResult(f"exit_code={completed.returncode}\n{output}",
                                is_error=completed.returncode != 0)
        else:
            path = self._resolve(str(arguments["path"]))
            if name == "read_file":
                lines = path.read_text(encoding="utf-8").splitlines()
                offset = int(arguments.get("offset", 1))
                limit = int(arguments.get("limit", 200))
                content = "\n".join(
                    f"{index + 1}| {line}"
                    for index, line in enumerate(lines)
                    if offset - 1 <= index < offset - 1 + limit
                )
                result = ToolResult(content)
            elif name == "write_file":
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(str(arguments["content"]), encoding="utf-8")
                result = ToolResult(f"Wrote /work/{path.relative_to(self.workspace).as_posix()}")
            elif name == "edit_file":
                content = path.read_text(encoding="utf-8")
                old_text = str(arguments["old_text"])
                if not old_text or content.count(old_text) != 1:
                    result = ToolResult.error("old_text must match exactly once")
                else:
                    path.write_text(content.replace(old_text, str(arguments["new_text"]), 1),
                                    encoding="utf-8")
                    result = ToolResult(f"Edited /work/{path.relative_to(self.workspace).as_posix()}")
            elif name == "list_dir":
                result = ToolResult("\n".join(
                    item.name + ("/" if item.is_dir() else "")
                    for item in sorted(path.iterdir())
                ))
            else:
                result = ToolResult.error(f"unsupported fake task tool: {name}")
        self.call_log.parent.mkdir(parents=True, exist_ok=True)
        with self.call_log.open("a", encoding="utf-8") as output:
            output.write(json.dumps({"name": name, "arguments": arguments,
                                     "result": str(result), "is_error": result.is_error},
                                    ensure_ascii=False) + "\n")
        return result

    async def aclose(self) -> None:
        """关闭 fake 控制对象，保留任务工作区供下一个进程挂载。"""
        self.active = False

    def _resolve(self, value: str) -> Path:
        """把 Docker 的 /work 路径映射到测试副本并检查目录包含关系。"""
        if value == "/work":
            relative = "."
        elif value.startswith("/work/"):
            relative = value[len("/work/"):]
        elif Path(value).is_absolute():
            raise ValueError("test fake accepts only paths under /work")
        else:
            relative = value
        root = self.workspace.resolve()
        resolved = (root / relative).resolve()
        if resolved != root and root not in resolved.parents:
            raise ValueError("test fake path escaped the synthetic task workspace")
        return resolved


def test_task_pauses_after_saved_edit_and_resumes_in_a_new_process(tmp_path_factory):
    """验证原生 Session、工作区及 Host 最近步骤跨两个 Python 进程继续使用。"""
    evidence_dir = os.environ.get("M3_EVIDENCE_DIR")
    evidence = Path(evidence_dir) if evidence_dir else tmp_path_factory.mktemp("m3")
    run_root = evidence / uuid.uuid4().hex
    task = TaskStore(run_root).create_demo_task()
    repo_root = Path(__file__).resolve().parents[1]
    script = '''
import asyncio, json, sys
from pathlib import Path
from learning.task_resume import ScriptedTaskProvider, run_task_turn
from learning.test_task_resume import FakeTaskEnvironment

root = Path(sys.argv[1])
task_id, action = sys.argv[2], sys.argv[3]
provider = ScriptedTaskProvider(action)
factory = lambda workspace: FakeTaskEnvironment(workspace, root / "fake-tool-calls.jsonl")
result = asyncio.run(run_task_turn(root, task_id, action, provider=provider,
                                   environment_factory=factory))
(root / f"provider-{action}.json").write_text(
    json.dumps(provider.observations, ensure_ascii=False, indent=2), encoding="utf-8")
(root / f"result-{action}.json").write_text(
    json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
'''
    child_env = os.environ.copy()
    existing_pythonpath = child_env.get("PYTHONPATH")
    child_env["PYTHONPATH"] = str(repo_root) + (
        os.pathsep + existing_pythonpath if existing_pythonpath else "")

    process_outputs: dict[str, dict[str, str | int]] = {}
    for action in ("pause", "resume"):
        completed = subprocess.run(
            [sys.executable, "-c", script, str(run_root), task.task_id, action],
            cwd=repo_root,
            env=child_env,
            capture_output=True,
            text=True,
            check=False,
        )
        (run_root / f"process-{action}.stdout.txt").write_text(completed.stdout, encoding="utf-8")
        (run_root / f"process-{action}.stderr.txt").write_text(completed.stderr, encoding="utf-8")
        process_outputs[action] = {"returncode": completed.returncode,
                                   "stdout": completed.stdout, "stderr": completed.stderr}
        assert completed.returncode == 0, f"{action} process failed: {completed.stderr}"

    pause = json.loads((run_root / "result-pause.json").read_text(encoding="utf-8"))
    resume = json.loads((run_root / "result-resume.json").read_text(encoding="utf-8"))
    pause_observations = json.loads(
        (run_root / "provider-pause.json").read_text(encoding="utf-8"))
    resume_observations = json.loads(
        (run_root / "provider-resume.json").read_text(encoding="utf-8"))
    calls = [json.loads(line) for line in
             (run_root / "fake-tool-calls.jsonl").read_text(encoding="utf-8").splitlines()]

    assert pause["stage"] == "paused"
    assert pause["turn_count"] == 1
    assert resume["stage"] == "completed"
    assert resume["turn_count"] == 2
    assert pause["workspace"] == resume["workspace"] == str(task.workspace)
    assert pause["session_key"] == resume["session_key"] == task.session_key
    assert pause_observations[0] == {"event": "read_original_file", "visible": True}
    assert pause_observations[-1] == {"event": "edit_result_returned", "visible": True}
    assert resume_observations[0]["event"] == "resume_loaded_prior_edit_result"
    assert resume_observations[0]["visible"] is True
    assert resume_observations[1] == {"event": "read_modified_file", "visible": True}
    assert resume_observations[2]["event"] == "unit_test_result"
    assert resume_observations[2]["passed"] is True
    assert [call["name"] for call in calls].count("edit_file") == 1
    assert {call["name"] for call in calls} == {"edit_file", "read_file", "exec"}
    assert resume["last_completed_step"]["validation"]["host_file_matches_expected"] is True
    assert (task.workspace / "calculator.py").read_text(encoding="utf-8") == FIXED_CALCULATOR
    assert "Ran 1 test" in resume["last_completed_step"]["tool_result"]
    assert "-    return left - right" in resume["diff"]
    assert "+    return left + right" in resume["diff"]

    # 父进程重新打开原生 SessionManager，读取第一进程已保存的工具结果。
    sessions = SessionManager(task.workspace, sessions_root=run_root / "sessions" / task.task_id)
    persisted = sessions.get_existing(task.session_key)
    assert persisted is not None
    persisted_edit = next(message for message in persisted.messages
                          if message.get("role") == "tool" and message.get("name") == "edit_file")
    assert persisted_edit["content"] == "Edited /work/calculator.py"
    final_task = TaskStore(run_root).load(task.task_id)
    assert final_task.stage == "completed"
    assert final_task.last_completed_step["candidate_content"] == FIXED_CALCULATOR

    prepared = prepare_delivery(run_root, task.task_id)
    delivery_id = prepared["delivery_id"]
    target_path = Path(prepared["target_path"])
    assert target_path.is_relative_to(run_root)
    assert task.workspace not in target_path.parents
    assert prepared["status"] == "pending"
    assert prepared["target_matches_baseline"] is True
    assert prepared["candidate_content"] == final_task.last_completed_step["candidate_content"]
    assert prepared["verification"] == final_task.last_completed_step["validation"]
    assert prepared["diff"] == resume["diff"]
    assert target_path.read_text(encoding="utf-8") == ORIGINAL_CALCULATOR

    preview = preview_delivery(run_root, delivery_id)
    assert preview["target_matches_baseline"] is True
    assert target_path.read_text(encoding="utf-8") == ORIGINAL_CALCULATOR
    unapproved = apply_delivery(run_root, delivery_id)
    assert unapproved["approval_required"] is True
    assert unapproved["applied"] is False
    assert target_path.read_text(encoding="utf-8") == ORIGINAL_CALCULATOR
    workspace_after_preview = "def add(left: int, right: int) -> int:\n    return 99\n"
    (task.workspace / "calculator.py").write_text(workspace_after_preview, encoding="utf-8")
    applied = apply_delivery(run_root, delivery_id, approved=True)
    assert applied["applied"] is True
    assert applied["status"] == "applied"
    assert target_path.read_text(encoding="utf-8") == preview["candidate_content"] == FIXED_CALCULATOR
    assert (task.workspace / "calculator.py").read_text(encoding="utf-8") == workspace_after_preview
    repeated = apply_delivery(run_root, delivery_id, approved=True)
    assert repeated["already_applied"] is True
    assert repeated["applied"] is False
    assert target_path.read_text(encoding="utf-8") == FIXED_CALCULATOR

    stale_preview = prepare_delivery(run_root, task.task_id)
    stale_target = Path(stale_preview["target_path"])
    assert stale_target.read_text(encoding="utf-8") == ORIGINAL_CALCULATOR
    stale_preview = preview_delivery(run_root, stale_preview["delivery_id"])
    changed_target_content = "Host synthetic target edit\n"
    stale_target.write_text(changed_target_content, encoding="utf-8")
    refused = apply_delivery(run_root, stale_preview["delivery_id"], approved=True)
    assert refused["reason"] == "target_changed"
    assert refused["status"] == "pending"
    assert stale_target.read_text(encoding="utf-8") == changed_target_content
    assert preview_delivery(run_root, stale_preview["delivery_id"])["target_matches_baseline"] is False

    # Windows 编辑器只转换换行也属于目标变化，不能归一化后继续覆盖。
    newline_preview = prepare_delivery(run_root, task.task_id)
    newline_target = Path(newline_preview["target_path"])
    changed_newlines = b"def add(left: int, right: int) -> int:\r\n    return left - right\r\n"
    newline_target.write_bytes(changed_newlines)
    assert preview_delivery(run_root, newline_preview["delivery_id"])["target_matches_baseline"] is False
    newline_refused = apply_delivery(run_root, newline_preview["delivery_id"], approved=True)
    assert newline_refused["reason"] == "target_changed"
    assert newline_refused["status"] == "pending"
    assert newline_target.read_bytes() == changed_newlines

    (evidence / "pause-resume-delivery-e2e.json").write_text(json.dumps({
        "backend": "test-only fake; tools constrained to this generated workspace",
        "provider": "scripted; no network model calls",
        "task_id": task.task_id,
        "workspace": str(task.workspace),
        "session_key": task.session_key,
        "processes": process_outputs,
        "provider_observations": {"pause": pause_observations, "resume": resume_observations},
        "tool_calls": calls,
        "persisted_edit_result": persisted_edit["content"],
        "final_file": (task.workspace / "calculator.py").read_text(encoding="utf-8"),
        "diff": resume["diff"],
        "validation": resume["last_completed_step"]["validation"],
        "delivery": {"preview": preview, "unapproved_apply": unapproved,
                     "apply": applied, "repeat_apply": repeated,
                     "stale_preview": stale_preview, "stale_apply": refused,
                     "stale_target_after_refusal": stale_target.read_text(encoding="utf-8"),
                     "newline_apply": newline_refused,
                     "newline_target_preserved": newline_target.read_bytes() == changed_newlines,
                     "workspace_after_preview": workspace_after_preview},
    }, ensure_ascii=False, indent=2), encoding="utf-8")


class UnverifiedResumeProvider(ScriptedTaskProvider):
    """模拟可注入 Provider 偏离验证指令，仍然报告完成的实际调用路径。"""

    def __init__(self, command: str, working_dir: str):
        """只替换恢复轮的命令和目录，沿用首个 read_file 调用。"""
        super().__init__("resume")
        self.command = command
        self.working_dir = working_dir

    async def chat(self, messages, tools=None, **kwargs):
        """Host 必须检查工具证据，不能信任 Provider 的完成声明。"""
        if self.call_count == 1:
            self.call_count += 1
            return LLMResponse(content=None, tool_calls=[ToolCallRequest(
                "unverified-exec", "exec",
                {"command": self.command, "working_dir": self.working_dir, "timeout": 30},
            )])
        if self.call_count == 2:
            self.call_count += 1
            return LLMResponse(content="验证已完成。")
        return await super().chat(messages, tools, **kwargs)


class OtherCommandEnvironment(FakeTaskEnvironment):
    """反例专用环境：额外允许一条不运行测试的无副作用 Python 命令。"""

    async def call(self, name: str, arguments: dict) -> ToolResult:
        """实际运行成功命令，验证它不会被 Host 记成单元测试成功。"""
        if name == "exec" and arguments.get("command") == "python -c pass":
            completed = subprocess.run(
                [sys.executable, "-c", "pass"], cwd=self.workspace,
                capture_output=True, text=True, check=False,
            )
            return ToolResult(f"exit_code={completed.returncode}\n",
                              is_error=completed.returncode != 0)
        return await super().call(name, arguments)


@pytest.mark.parametrize("scenario", ["other_command", "other_directory", "failed_test"])
async def test_resume_requires_the_actual_project_test_result(tmp_path, scenario):
    """成功的其他命令、其他目录的零测试与实际失败均不能生成可交付快照。"""
    store = TaskStore(tmp_path)
    task = store.create_demo_task()

    def factory(workspace):
        """每个 turn 新建环境，继续使用同一个合成工作区。"""
        return OtherCommandEnvironment(workspace, tmp_path / "tool-calls.jsonl")

    await run_task_turn(tmp_path, task.task_id, "pause",
                        provider=ScriptedTaskProvider("pause"), environment_factory=factory)
    command = "python -m unittest -q"
    working_dir = "/work"
    if scenario == "other_command":
        command = "python -c pass"
    elif scenario == "other_directory":
        (task.workspace / "empty").mkdir()
        working_dir = "/work/empty"
    else:
        # 保持 calculator 候选正确，仅让项目测试真实失败。
        (task.workspace / "test_calculator.py").write_text(
            "import unittest\nclass FailingTest(unittest.TestCase):\n"
            "    def test_failure(self):\n        self.fail('expected failure')\n",
            encoding="utf-8",
        )
    error = "did not return exit_code=0" if scenario == "failed_test" else "has no result"
    with pytest.raises(RuntimeError, match=error):
        await run_task_turn(tmp_path, task.task_id, "resume",
                            provider=UnverifiedResumeProvider(command, working_dir),
                            environment_factory=factory)

    saved = store.load(task.task_id)
    assert saved.stage == "paused"
    assert saved.turn_count == 1
    assert "candidate_content" not in saved.last_completed_step
    with pytest.raises(RuntimeError, match="no completed calculator candidate snapshot"):
        prepare_delivery(tmp_path, task.task_id)
