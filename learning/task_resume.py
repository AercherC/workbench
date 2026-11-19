"""Continuum M2/M3 合成任务入口：Host 持有身份与交付记录，nanobot 持有会话历史。"""
from __future__ import annotations

import argparse
import asyncio
import json
import sqlite3
import uuid
from collections.abc import Callable, Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from difflib import unified_diff
from pathlib import Path
from typing import Any, Literal

from learning.project_memory_runtime import ProjectRuntime
from learning.task_environment import TOOL_NAMES, TaskEnvironment
from nanobot.agent.loop import AgentLoop
from nanobot.agent.tools.registry import ToolRegistry
from nanobot.bus import MessageBus
from nanobot.nanobot import Nanobot, SessionSnapshot
from nanobot.providers.base import GenerationSettings, LLMProvider, LLMResponse, ToolCallRequest
from nanobot.session.manager import SessionManager

TASK_IMAGE = "nanobot-real-bugs:20261023"
PROJECT_ID = "synthetic-addition-demo"
ORIGINAL_CALCULATOR = "def add(left: int, right: int) -> int:\n    return left - right\n"
FIXED_CALCULATOR = "def add(left: int, right: int) -> int:\n    return left + right\n"
TEST_COMMAND = "python -m unittest -q"
TEST_SOURCE = '''import unittest

from calculator import add


class CalculatorTests(unittest.TestCase):
    def test_add_uses_sum(self):
        self.assertEqual(add(2, 3), 5)


if __name__ == "__main__":
    unittest.main()
'''

TaskStage = Literal["ready", "paused", "completed"]
TaskAction = Literal["pause", "resume"]


@dataclass(frozen=True, slots=True)
class TaskRecord:
    """从 Host SQLite 读取的固定任务身份与最近已完成步骤。"""

    task_id: str
    workspace: Path
    session_key: str
    project_id: str
    goal: str
    stage: TaskStage
    turn_count: int
    last_completed_step: dict[str, Any] | None


@dataclass(frozen=True, slots=True)
class DeliveryRecord:
    """Host 已准备的单文件候选、目标基线与验证摘要。"""

    delivery_id: str
    task_id: str
    target_path: Path
    baseline_content: str
    candidate_content: str
    verification: dict[str, Any]
    status: Literal["pending", "applied"]


# 测试替身直接继承现有环境，保留 factory 接缝而不另建一套后端接口。
EnvironmentFactory = Callable[[Path], TaskEnvironment]


class TaskStore:
    """在 M1 事实库之外保存 Host 分配的任务身份及 turn 边界结果。"""

    def __init__(self, root: Path):
        """固定本轮任务数据库位置，并确保最小任务表存在。"""
        self.root = Path(root).expanduser().resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.database = self.root / "tasks.sqlite3"
        with self._connection() as db:
            db.execute("""
                CREATE TABLE IF NOT EXISTS tasks (
                    task_id TEXT PRIMARY KEY,
                    workspace TEXT NOT NULL,
                    session_key TEXT NOT NULL,
                    project_id TEXT NOT NULL,
                    goal TEXT NOT NULL,
                    stage TEXT NOT NULL CHECK (stage IN ('ready', 'paused', 'completed')),
                    turn_count INTEGER NOT NULL,
                    last_completed_step TEXT,
                    updated_at TEXT NOT NULL
                )
            """)
            db.execute("""
                CREATE TABLE IF NOT EXISTS deliveries (
                    delivery_id TEXT PRIMARY KEY,
                    task_id TEXT NOT NULL,
                    target_path TEXT NOT NULL,
                    baseline_content TEXT NOT NULL,
                    candidate_content TEXT NOT NULL,
                    verification TEXT NOT NULL,
                    status TEXT NOT NULL CHECK (status IN ('pending', 'applied')),
                    created_at TEXT NOT NULL,
                    applied_at TEXT
                )
            """)

    @contextmanager
    def _connection(self) -> Iterator[sqlite3.Connection]:
        """统一提交或回滚单次 SQLite 操作，并在退出时关闭连接。"""
        with closing(sqlite3.connect(self.database)) as db:
            with db:
                yield db

    def create_demo_task(self, *, project_id: str = PROJECT_ID) -> TaskRecord:
        """创建一个 Host 管理的合成代码副本，不接触用户真实项目。"""
        task_id = uuid.uuid4().hex
        workspace = self.root / "tasks" / task_id / "workspace"
        workspace.mkdir(parents=True)
        (workspace / "calculator.py").write_text(ORIGINAL_CALCULATOR, encoding="utf-8")
        (workspace / "test_calculator.py").write_text(TEST_SOURCE, encoding="utf-8")
        session_key = f"continuum:task:{task_id}"
        goal = "修复 calculator.add，使两个整数相加，并运行项目自带的单元测试。"
        with self._connection() as db:
            db.execute(
                """INSERT INTO tasks
                   (task_id, workspace, session_key, project_id, goal, stage,
                    turn_count, last_completed_step, updated_at)
                   VALUES (?, ?, ?, ?, ?, 'ready', 0, NULL, ?)""",
                (task_id, str(workspace.resolve()), session_key, project_id, goal, _now()),
            )
        return self.load(task_id)

    def load(self, task_id: str) -> TaskRecord:
        """按数据库中的 Host 身份读取任务，不从模型或工作区重建映射。"""
        with self._connection() as db:
            db.row_factory = sqlite3.Row
            row = db.execute("SELECT * FROM tasks WHERE task_id = ?", (task_id,)).fetchone()
        if row is None:
            raise KeyError(f"unknown task id: {task_id}")
        step = json.loads(row["last_completed_step"]) if row["last_completed_step"] else None
        return TaskRecord(
            task_id=row["task_id"],
            workspace=Path(row["workspace"]),
            session_key=row["session_key"],
            project_id=row["project_id"],
            goal=row["goal"],
            stage=row["stage"],
            turn_count=row["turn_count"],
            last_completed_step=step,
        )

    def for_project(self, project_id: str) -> list[TaskRecord]:
        """从既有 Host 映射列出项目任务，供固定会话归属检查和旧布局迁移使用。"""
        with self._connection() as db:
            rows = db.execute("SELECT task_id FROM tasks WHERE project_id=?", (project_id,)).fetchall()
        return [self.load(row[0]) for row in rows]

    def finish_turn(
        self,
        task_id: str,
        *,
        expected_stage: TaskStage,
        next_stage: TaskStage,
        step: dict[str, Any],
    ) -> TaskRecord:
        """仅在工具 turn、Session 保存和环境关闭成功后推进一条任务记录。"""
        with self._connection() as db:
            changed = db.execute(
                """UPDATE tasks SET stage = ?, turn_count = turn_count + 1,
                          last_completed_step = ?, updated_at = ?
                   WHERE task_id = ? AND stage = ?""",
                (next_stage, json.dumps(step, ensure_ascii=False), _now(), task_id, expected_stage),
            ).rowcount
        if changed != 1:
            raise RuntimeError(f"task {task_id} is no longer at stage {expected_stage}")
        return self.load(task_id)

    def target_path(self, delivery_id: str) -> Path:
        """由 Host delivery_id 派生唯一目标，并拒绝离开任务运行目录的路径。"""
        if len(delivery_id) != 32 or any(char not in "0123456789abcdef" for char in delivery_id):
            raise ValueError("invalid delivery id")
        path = self.root / "delivery-targets" / delivery_id / "calculator.py"
        resolved = path.resolve()
        if resolved != path or self.root not in resolved.parents:
            raise ValueError("synthetic delivery target must remain under the task root")
        return path

    def save_delivery(
        self,
        *,
        delivery_id: str,
        task_id: str,
        baseline_content: str,
        candidate_content: str,
        verification: dict[str, Any],
    ) -> DeliveryRecord:
        """持久化 Host 固定的目标、原文、候选快照及既有验证摘要。"""
        target_path = self.target_path(delivery_id)
        with self._connection() as db:
            db.execute(
                """INSERT INTO deliveries
                   (delivery_id, task_id, target_path, baseline_content,
                    candidate_content, verification, status, created_at, applied_at)
                   VALUES (?, ?, ?, ?, ?, ?, 'pending', ?, NULL)""",
                (delivery_id, task_id, str(target_path), baseline_content, candidate_content,
                 json.dumps(verification, ensure_ascii=False), _now()),
            )
        return self.load_delivery(delivery_id)

    def load_delivery(self, delivery_id: str) -> DeliveryRecord:
        """读取交付快照，并核对持久化目标仍是 Host 派生的单文件路径。"""
        with self._connection() as db:
            db.row_factory = sqlite3.Row
            row = db.execute(
                "SELECT * FROM deliveries WHERE delivery_id = ?", (delivery_id,)
            ).fetchone()
        if row is None:
            raise KeyError(f"unknown delivery id: {delivery_id}")
        target_path = self.target_path(delivery_id)
        if Path(row["target_path"]) != target_path:
            raise ValueError("delivery target does not match its Host identity")
        return DeliveryRecord(
            delivery_id=row["delivery_id"],
            task_id=row["task_id"],
            target_path=target_path,
            baseline_content=row["baseline_content"],
            candidate_content=row["candidate_content"],
            verification=json.loads(row["verification"]),
            status=row["status"],
        )

    def mark_delivery_applied(self, delivery_id: str) -> DeliveryRecord:
        """将已写入候选内容的 pending 交付记录标为 applied。"""
        with self._connection() as db:
            db.execute(
                "UPDATE deliveries SET status = 'applied', applied_at = ? "
                "WHERE delivery_id = ? AND status = 'pending'",
                (_now(), delivery_id),
            )
        return self.load_delivery(delivery_id)


class ScriptedTaskProvider(LLMProvider):
    """固定两轮演示 Provider；只按 Nanobot 实际传入的工具历史推进。"""

    def __init__(self, action: TaskAction):
        """按 Host 当前 turn 构造无网络、固定响应的演示 Provider。"""
        super().__init__(provider_name="scripted-task-m2")
        self.generation = GenerationSettings(temperature=0, max_tokens=500)
        self.action = action
        self.call_count = 0
        self.observations: list[dict[str, Any]] = []

    def get_default_model(self) -> str:
        """返回离线 Provider 标识，不连接模型服务。"""
        return "scripted-task-m2"

    async def chat(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        **kwargs: Any,
    ) -> LLMResponse:
        """第一轮只编辑；恢复轮先读文件，再用受限测试命令验证。"""
        call = self.call_count
        self.call_count += 1
        tool_messages = [message for message in messages if message.get("role") == "tool"]
        if self.action == "pause" and call == 0:
            return _tool_call("m2-read-before-edit", "read_file", {"path": "calculator.py"})
        if self.action == "pause" and call == 1:
            previous = _latest_tool(tool_messages)
            content = str(previous.get("content", "")) if previous else ""
            visible = bool(previous and previous.get("name") == "read_file"
                           and "return left - right" in content)
            self.observations.append({"event": "read_original_file", "visible": visible})
            if not visible:
                raise RuntimeError("scripted pause did not read the original file before editing")
            return _tool_call(
                "m2-edit-calculator",
                "edit_file",
                {"path": "calculator.py", "old_text": "return left - right",
                 "new_text": "return left + right"},
            )
        if self.action == "pause" and call == 2:
            previous = _latest_tool(tool_messages)
            visible = bool(previous and previous.get("name") == "edit_file"
                           and "Edited /work/calculator.py" in str(previous.get("content", "")))
            self.observations.append({"event": "edit_result_returned", "visible": visible})
            if not visible:
                raise RuntimeError("scripted pause did not receive the edit tool result")
            return LLMResponse(content="修改工具已成功返回；本轮到此结束。")
        if self.action == "resume" and call == 0:
            previous_edit = next((message for message in reversed(tool_messages)
                                  if message.get("name") == "edit_file"), None)
            visible = bool(previous_edit and "Edited /work/calculator.py"
                           in str(previous_edit.get("content", "")))
            self.observations.append({
                "event": "resume_loaded_prior_edit_result",
                "visible": visible,
                "tool_name": previous_edit.get("name") if previous_edit else None,
                "tool_result": previous_edit.get("content") if previous_edit else None,
            })
            if not visible:
                raise RuntimeError("resumed native Session is missing the completed edit result")
            return _tool_call("m2-read-existing-file", "read_file", {"path": "calculator.py"})
        if self.action == "resume" and call == 1:
            previous = _latest_tool(tool_messages)
            content = str(previous.get("content", "")) if previous else ""
            observed = "return left + right" in content
            self.observations.append({"event": "read_modified_file", "visible": observed})
            if not previous or previous.get("name") != "read_file" or not observed:
                raise RuntimeError("resume turn did not read the existing modification")
            return _tool_call(
                "m2-run-unit-tests",
                "exec",
                {"command": TEST_COMMAND, "working_dir": "/work", "timeout": 30},
            )
        if self.action == "resume" and call == 2:
            previous = _latest_tool(tool_messages)
            result = str(previous.get("content", "")) if previous else ""
            passed = bool(previous and previous.get("name") == "exec"
                          and result.startswith("exit_code=0\n"))
            self.observations.append({"event": "unit_test_result", "passed": passed,
                                      "tool_result": result})
            if not passed:
                raise RuntimeError("unit test command did not return exit_code=0")
            return LLMResponse(content="已读取现有修改并完成单元测试验证。")
        raise RuntimeError(f"unexpected scripted {self.action} provider call {call + 1}")


async def run_task_turn(
    root: Path,
    task_id: str,
    action: TaskAction,
    *,
    provider: LLMProvider,
    environment_factory: EnvironmentFactory | None = None,
    project_runtime: ProjectRuntime | None = None,
) -> dict[str, Any]:
    """运行一个 turn；恢复使用记录中的同一工作区和 nanobot 原生 Session。

    ``environment_factory`` 仅供合成任务测试注入；缺省路径始终创建 Docker 环境。
    ``project_runtime`` 由 Host 创建并关闭；本函数仅拥有独立模式的 Nanobot 和本轮环境。
    """
    store = TaskStore(root)
    task = store.load(task_id)
    expected_stage: TaskStage = "ready" if action == "pause" else "paused"
    next_stage: TaskStage = "paused" if action == "pause" else "completed"
    if task.stage != expected_stage:
        raise RuntimeError(f"task {task_id} is at {task.stage}, expected {expected_stage}")
    if not task.workspace.is_dir():
        raise FileNotFoundError(f"task workspace is missing: {task.workspace}")

    if project_runtime is not None:
        if (project_runtime.identity != task.project_id
                or project_runtime.db.project(task.session_key) != task.project_id
                or project_runtime.loop.workspace != task.workspace):
            raise ValueError("task runtime does not match its Host project/workspace binding")
        bot = project_runtime.bot
    else:
        session_root = store.root / "sessions" / task.task_id
        manager = SessionManager(task.workspace, sessions_root=session_root)
        loop = AgentLoop(
            bus=MessageBus(),
            provider=provider,
            workspace=task.workspace,
            model=provider.get_default_model(),
            max_iterations=3,
            restrict_to_workspace=True,
            session_manager=manager,
            tool_registry=ToolRegistry(),
        )
        bot = Nanobot(loop)
    environment = environment_factory(task.workspace) if environment_factory else TaskEnvironment(
        task.workspace, TASK_IMAGE)
    started = False
    try:
        if project_runtime is not None:
            await project_runtime.prepare_session(task.session_key)
            await project_runtime.rescan()
        await environment.start()
        started = True
        # 复用 TaskEnvironment.install，经 bot._loop 内部接缝替换完整 registry 与 TaskContext。
        installed = environment.install(bot)
        if installed != sorted(TOOL_NAMES):
            raise RuntimeError(f"unexpected task tool registry: {installed}")

        if action == "resume":
            prior = await bot.sessions.export(task.session_key)
            _require_prior_edit(task, prior)
            completed = task.last_completed_step or {}
            prompt = (
                f"繼續任務：{task.goal}\n"
                f"Host 记录的上次已完成步骤：{completed.get('tool_name')} -> "
                f"{completed.get('tool_result')}\n"
                "先从当前会话历史核对上次工具结果，再用 read_file 读取现有 calculator.py；"
                "确认修改已经存在后，运行 python -m unittest -q 验证。不要重做已完成的编辑。"
            )
        else:
            prompt = (
                f"{task.goal} 本轮只完成必要的一行修改；等待修改工具成功返回后停止，"
                "不要在本轮运行测试。"
            )

        result = await bot.run(prompt, session_key=task.session_key)
        if result.error:
            raise RuntimeError(result.error)
        snapshot = await bot.sessions.export(task.session_key)
        if snapshot is None or snapshot.key != task.session_key:
            raise RuntimeError("nanobot did not persist the task Session")
        turn_messages = _messages_after_latest_user(snapshot.messages)
        tool_messages = [message for message in turn_messages if message.get("role") == "tool"]
        # 同一份读取结果用于检查、候选快照和返回 diff，避免重新读取可变工作区。
        current = (task.workspace / "calculator.py").read_text(encoding="utf-8")
        if current != FIXED_CALCULATOR:
            raise RuntimeError("the task workspace does not contain the requested edit")

        if action == "pause":
            edit = next((message for message in reversed(tool_messages)
                         if message.get("name") == "edit_file"), None)
            if edit is None or "Edited /work/calculator.py" not in str(edit.get("content", "")):
                raise RuntimeError("completed edit result is absent from the persisted Session")
            step = {"turn": task.turn_count + 1, "tool_name": "edit_file",
                    "tool_result": str(edit["content"])}
        else:
            read = next((message for message in tool_messages if message.get("name") == "read_file"), None)
            read_result = str(read.get("content", "")) if read else ""
            if "return left + right" not in read_result:
                raise RuntimeError("resume turn did not read the existing edited file")
            check_result = _require_test_result(turn_messages)
            step = {"turn": task.turn_count + 1, "tool_name": "exec",
                    "tool_result": check_result,
                    "validation": {"read_file": read_result, "command": TEST_COMMAND,
                                   "exit_code": 0, "host_file_matches_expected": True},
                    "candidate_path": "calculator.py", "candidate_content": current}
    finally:
        try:
            if project_runtime is None:
                await bot.aclose()
        finally:
            if started:
                await environment.aclose()

    updated = store.finish_turn(
        task_id,
        expected_stage=expected_stage,
        next_stage=next_stage,
        step=step,
    )
    # 执行证据与环境清理已确认，先保存任务进度；抽取失败仅留下原有 jobs/游标。
    if project_runtime is not None:
        await project_runtime.sync()
    return {
        "task_id": updated.task_id,
        "project_id": updated.project_id,
        "stage": updated.stage,
        "turn_count": updated.turn_count,
        "workspace": str(updated.workspace),
        "session_key": updated.session_key,
        "last_completed_step": updated.last_completed_step,
        "candidate_content": current if updated.stage == "completed" else None,
        "diff": _calculator_diff(ORIGINAL_CALCULATOR, current),
        "environment": dict(environment.evidence),
        "memory_sync": project_runtime.sync_status() if project_runtime is not None else None,
    }


def prepare_delivery(root: Path, task_id: str) -> dict[str, Any]:
    """从 Host 已保存的成功候选快照准备单文件预览，不读取或修改 workspace。"""
    store = TaskStore(root)
    task = store.load(task_id)
    step = task.last_completed_step or {}
    candidate = step.get("candidate_content")
    verification = step.get("validation")
    if task.stage != "completed" or step.get("candidate_path") != "calculator.py":
        raise RuntimeError("task has no completed calculator candidate snapshot")
    if candidate != FIXED_CALCULATOR or not isinstance(verification, dict):
        raise RuntimeError("task candidate does not match the supported synthetic change")
    if (verification.get("command") != TEST_COMMAND or verification.get("exit_code") != 0
            or verification.get("host_file_matches_expected") is not True):
        raise RuntimeError("task candidate has no successful Host verification result")

    delivery_id = uuid.uuid4().hex
    target_path = store.target_path(delivery_id)
    target_path.parent.mkdir(parents=True, exist_ok=False)
    # 只创建 Host 合成目标的原始版本；候选内容须通过后续显式 apply 写入。
    with target_path.open("x", encoding="utf-8", newline="") as target:
        target.write(ORIGINAL_CALCULATOR)
    record = store.save_delivery(
        delivery_id=delivery_id,
        task_id=task_id,
        baseline_content=ORIGINAL_CALCULATOR,
        candidate_content=candidate,
        verification=verification,
    )
    return _delivery_preview(record)


def preview_delivery(root: Path, delivery_id: str) -> dict[str, Any]:
    """展示持久化候选、目标现状、统一 diff 与该候选对应的测试结果。"""
    return _delivery_preview(TaskStore(root).load_delivery(delivery_id))


def _delivery_preview(record: DeliveryRecord) -> dict[str, Any]:
    """从已载入的交付记录构造预览，按原始字节识别包括换行在内的目标变化。"""
    return {
        "delivery_id": record.delivery_id,
        "task_id": record.task_id,
        "target_path": str(record.target_path),
        "status": record.status,
        "target_matches_baseline": record.target_path.read_bytes() == record.baseline_content.encode("utf-8"),
        "baseline_content": record.baseline_content,
        "candidate_content": record.candidate_content,
        "verification": record.verification,
        "diff": _calculator_diff(record.baseline_content, record.candidate_content),
    }


def apply_delivery(root: Path, delivery_id: str, *, approved: bool = False) -> dict[str, Any]:
    """仅在显式批准且目标仍等于预览基线时写入 Host 固定的候选快照。"""
    store = TaskStore(root)
    record = store.load_delivery(delivery_id)
    if record.status == "applied":
        return {"delivery_id": delivery_id, "status": "applied", "already_applied": True,
                "applied": False, "target_path": str(record.target_path)}
    if not approved:
        return {"delivery_id": delivery_id, "status": "pending", "approval_required": True,
                "applied": False, "target_path": str(record.target_path)}

    if record.target_path.read_bytes() != record.baseline_content.encode("utf-8"):
        return {"delivery_id": delivery_id, "status": "pending", "reason": "target_changed",
                "applied": False, "target_path": str(record.target_path)}
    record.target_path.write_bytes(record.candidate_content.encode("utf-8"))
    applied = store.mark_delivery_applied(delivery_id)
    return {"delivery_id": applied.delivery_id, "status": applied.status, "applied": True,
            "target_path": str(applied.target_path), "candidate_content": applied.candidate_content}


def _calculator_diff(baseline: str, candidate: str) -> str:
    """生成固定 calculator.py 目标的 unified diff。"""
    return "".join(unified_diff(
        baseline.splitlines(keepends=True), candidate.splitlines(keepends=True),
        fromfile="a/calculator.py", tofile="b/calculator.py"))


def _require_prior_edit(task: TaskRecord, snapshot: SessionSnapshot | None) -> None:
    """恢复前确认原生 Session 中仍有 Host 已记录的那次 edit_file 结果。"""
    step = task.last_completed_step or {}
    if snapshot is None or snapshot.key != task.session_key:
        raise RuntimeError("the original nanobot Session is not available for this task")
    expected = step.get("tool_result")
    persisted = next((message for message in reversed(snapshot.messages)
                      if message.get("role") == "tool" and message.get("name") == "edit_file"), None)
    if not expected or not persisted or persisted.get("content") != expected:
        raise RuntimeError("the original Session does not contain the recorded edit result")


def _messages_after_latest_user(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """限定本次 turn 的请求和结果，避免将历史测试当作本轮验证。"""
    start = max((index for index, message in enumerate(messages)
                 if message.get("role") == "user"), default=-1)
    return messages[start + 1:]


def _require_test_result(messages: list[dict[str, Any]]) -> str:
    """按调用 ID 绑定实际测试命令、工作目录及最近结果，禁止用其他成功命令替代。"""
    calls = {call["id"]: call["function"]
             for message in messages if message.get("role") == "assistant"
             for call in message.get("tool_calls", [])}
    for message in reversed(messages):
        if message.get("role") != "tool" or message.get("name") != "exec":
            continue
        function = calls[message["tool_call_id"]]
        arguments = json.loads(function["arguments"])
        if (function["name"] != "exec" or arguments.get("command") != TEST_COMMAND
                or arguments.get("working_dir", "/work") != "/work"):
            continue
        result = str(message["content"])
        if not result.startswith("exit_code=0\n"):
            raise RuntimeError("resume unit test did not return exit_code=0")
        return result
    raise RuntimeError("resume turn has no result for python -m unittest -q in /work")


def _latest_tool(messages: list[dict[str, Any]]) -> dict[str, Any] | None:
    """返回 Provider 请求中最近一次已完成的工具结果。"""
    return messages[-1] if messages else None


def _tool_call(call_id: str, name: str, arguments: dict[str, Any]) -> LLMResponse:
    """构造一个标准 nanobot Provider 工具调用响应。"""
    return LLMResponse(content=None, tool_calls=[ToolCallRequest(call_id, name, arguments)])


def _now() -> str:
    """为 Host 任务更新记录 UTC 时间。"""
    return datetime.now(UTC).isoformat()


def main() -> None:
    """命令行用 scripted Provider 演示；apply 是单独的 Host 操作。"""
    parser = argparse.ArgumentParser(description="Continuum synthetic task resume and delivery demo")
    subparsers = parser.add_subparsers(dest="command", required=True)
    create = subparsers.add_parser("create", help="create one synthetic task copy")
    create.add_argument("--root", type=Path, required=True)
    for name in ("pause", "resume"):
        command = subparsers.add_parser(name)
        command.add_argument("--root", type=Path, required=True)
        command.add_argument("--task-id", required=True)
    prepare = subparsers.add_parser("prepare", help="prepare one fixed calculator preview")
    prepare.add_argument("--root", type=Path, required=True)
    prepare.add_argument("--task-id", required=True)
    preview = subparsers.add_parser("preview", help="show a stored delivery preview")
    preview.add_argument("--root", type=Path, required=True)
    preview.add_argument("--delivery-id", required=True)
    apply = subparsers.add_parser("apply", help="apply only a Host-approved preview")
    apply.add_argument("--root", type=Path, required=True)
    apply.add_argument("--delivery-id", required=True)
    apply.add_argument("--approve", action="store_true",
                        help="explicit Host confirmation to write the previewed candidate")
    status = subparsers.add_parser("status", help="show a task or delivery status")
    status.add_argument("--root", type=Path, required=True)
    identity = status.add_mutually_exclusive_group(required=True)
    identity.add_argument("--task-id")
    identity.add_argument("--delivery-id")
    args = parser.parse_args()

    if args.command == "create":
        task = TaskStore(args.root).create_demo_task()
        print(task.task_id)
        return
    if args.command == "status":
        value = (_task_summary(TaskStore(args.root).load(args.task_id)) if args.task_id
                 else preview_delivery(args.root, args.delivery_id))
    elif args.command == "prepare":
        value = prepare_delivery(args.root, args.task_id)
    elif args.command == "preview":
        value = preview_delivery(args.root, args.delivery_id)
    elif args.command == "apply":
        value = apply_delivery(args.root, args.delivery_id, approved=args.approve)
    else:
        action: TaskAction = args.command
        value = asyncio.run(run_task_turn(
            args.root, args.task_id, action, provider=ScriptedTaskProvider(action)))
    print(json.dumps(value, ensure_ascii=False, indent=2))


def _task_summary(task: TaskRecord) -> dict[str, Any]:
    """输出可读的 Host 任务摘要，不把记忆库当作执行状态。"""
    return {"task_id": task.task_id, "project_id": task.project_id,
            "stage": task.stage, "turn_count": task.turn_count,
            "workspace": str(task.workspace), "session_key": task.session_key,
            "last_completed_step": task.last_completed_step}


if __name__ == "__main__":
    main()
