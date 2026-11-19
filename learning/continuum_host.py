"""Continuum 最小可信 Host：关联项目记忆、原生会话、合成任务与交付。"""
from __future__ import annotations

import argparse
import asyncio
import json
import re
import uuid
from copy import deepcopy
from pathlib import Path

from learning.memory_extraction import ProviderExtractor
from learning.project_memory import Candidate, MemoryDB
from learning.project_memory_runtime import Extractor, ProjectRuntime
from learning.task_resume import (
    EnvironmentFactory,
    ScriptedTaskProvider,
    TaskAction,
    TaskRecord,
    TaskStore,
    _task_summary,
    apply_delivery,
    prepare_delivery,
    preview_delivery,
    run_task_turn,
)
from nanobot.providers.base import LLMProvider, LLMResponse
from nanobot.runtime_context import public_history_messages
from nanobot.session.location import SessionLocation
from nanobot.session.manager import SessionManager


class ReferenceProvider(LLMProvider):
    """离线展示实际注入的引用；不是自然语言问答模型或效果评测。"""

    def __init__(self):
        """固定离线 Provider，不自动检测或加载真实模型配置。"""
        super().__init__(provider_name="scripted-references")

    def get_default_model(self) -> str:
        """显式离线标识；不读取配置或凭据。"""
        return "scripted-references"

    async def chat(self, messages, tools=None, model=None, **kwargs):
        """只回显本轮上下文中的结构化引用，不从旧对话猜测事实。"""
        content = str(messages[-1].get("content", ""))
        rows = []
        for line in content.splitlines():
            if line.startswith(r"\u005b"):
                rows = json.loads(line.replace(r"\u005b", "[").replace(r"\u005d", "]"))
        return LLMResponse(content=json.dumps({"mode": "scripted reference display", "references": rows},
                                             ensure_ascii=False))


class ContinuumHost:
    """调用方拥有 Host；每个方法创建并关闭 Runtime，DB 在 close 时关闭。"""

    def __init__(self, root: Path):
        """root 只承载本次 Host 的合成项目、任务、会话与交付。"""
        self.root = root.expanduser().resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.memory = MemoryDB(self.root / "memory.sqlite3")
        self.tasks = TaskStore(self.root)

    def close(self) -> None:
        """所有 Runtime 关闭后再关闭共享记忆库。"""
        self.memory.close()

    def register(self, name: str) -> str:
        """只创建 Host 管理的合成项目，不接受用户仓库路径。"""
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,40}", name):
            raise ValueError("project name must contain 1-40 ASCII letters, digits, _ or -")
        root = self.root / "projects" / name
        if root.resolve() != root:
            raise ValueError("project directory must not redirect outside Host storage")
        root.mkdir(parents=True, exist_ok=True)
        return self.memory.register(root)

    def project_root(self, project: str) -> Path:
        """选取已注册身份并检查其仍属于本 Host 的项目存储。"""
        row = self.memory.db.execute("SELECT root FROM projects WHERE id=?", (project,)).fetchone()
        if row is None:
            raise ValueError("unregistered project")
        root = Path(row[0])
        if root.parent != self.root / "projects" or root.resolve() != root:
            raise ValueError("project is outside managed Host storage")
        return root

    def create_task(self, project: str) -> TaskRecord:
        """在既有 TaskStore 建立 project→task→session 关联，执行副本独立。"""
        self.project_root(project)
        task = self.tasks.create_demo_task(project_id=project)
        self.memory.bind(task.session_key, project)
        return task

    def _legacy_sessions(self, project: str, task: TaskRecord) -> SessionManager | None:
        """仅识别既有 task/workspace 映射对应的旧原生 namespace，不猜测其他存储位置。"""
        root = self.root / "sessions" / project
        if not root.is_dir():
            return None
        namespace = SessionLocation._find_workspace_namespace(task.workspace.resolve(), root)
        if namespace is None:
            return None
        if not task.workspace.is_dir():
            raise FileNotFoundError("legacy execution workspace is missing; refusing to recreate it")
        return SessionManager(task.workspace, sessions_root=root)

    def check_sessions(self, project: str) -> SessionManager:
        """工具副作用前检查稳定存储；旧布局必须显式迁移，不能用空会话继续任务。"""
        manager = SessionManager(self.project_root(project), sessions_root=self.root / "sessions" / project)
        for task in self.tasks.for_project(project):
            if self.memory.project(task.session_key) != project:
                raise ValueError("task session does not match its Host project")
            current = manager.get_existing(task.session_key)
            if current is None:
                legacy = self._legacy_sessions(project, task)
                if legacy is not None and legacy.get_existing(task.session_key) is not None:
                    raise ValueError("legacy task Session requires migrate-sessions --project-id " + project)
                if task.stage != "ready":
                    raise ValueError("persisted task Session is missing; refusing empty-history recovery")
            elif task.stage == "ready":
                raise ValueError("ready task already has persisted history; explicit reconciliation required")
        return manager

    def migrate_sessions(self, project: str) -> dict:
        """显式将已知旧任务会话复制至项目锚点，保留 generation/来源/游标及旧库。"""
        target = SessionManager(self.project_root(project), sessions_root=self.root / "sessions" / project)
        migrated = []
        for task in self.tasks.for_project(project):
            if self.memory.project(task.session_key) != project:
                raise ValueError("task session does not match its Host project")
            old = self._legacy_sessions(project, task)
            if old is None:
                continue
            session = old.get_existing(task.session_key)
            if session is None:
                if task.stage != "ready":
                    raise ValueError("legacy task Session is missing")
                continue
            marker = str(old.sessions_dir)
            current = target.get_existing(task.session_key)
            if current is not None:
                if current.metadata.get("continuum_legacy_namespace") == marker:
                    continue
                raise ValueError("target Session already exists; refusing conflicting legacy history")
            binding = self.memory.db.execute("SELECT generation,cursor FROM bindings WHERE session=?",
                                             (task.session_key,)).fetchone()
            if (binding[0] and binding[0] != session.generation) or binding[1] > len(session.messages):
                raise ValueError("legacy history does not match its memory generation/cursor")
            visible = public_history_messages(session.messages)
            consumed = self.memory.db.execute("""SELECT position,role,raw FROM sources
                WHERE session=? AND generation=? AND position<? ORDER BY position""",
                (task.session_key, binding[0], binding[1])).fetchall()
            if len(consumed) != binding[1] or any(
                row[0] != index or row[1] != visible[index]["role"] or row[2] != visible[index]["content"]
                for index, row in enumerate(consumed)
            ):
                raise ValueError("legacy consumed prefix does not match its original sources")
            # 原生管理接口复制完整 Session；新库需要非 persisted 标志，不能生成新代际。
            copied = deepcopy(session)
            copied.persisted, copied.revision = False, 0
            target.save(copied)
            facts = old.project_history(task.session_key, lambda reader: list(reader.all_facts()))
            target.append_history(task.session_key, facts)
            copied = target.get_existing(task.session_key)
            assert copied is not None
            copied.metadata["continuum_legacy_namespace"] = marker
            target.save(copied)
            self.memory.enqueue(task.session_key)
            migrated.append(task.session_key)
        return {"project_id": project, "migrated_sessions": migrated,
                "session_directory": str(target.sessions_dir)}

    async def chat(self, project: str, text: str, *, session: str | None = None,
                   provider: LLMProvider | None = None,
                   extractor: Extractor | ProviderExtractor | None = None) -> dict:
        """显式选项目的无工具问答；新会话由 Host 分配，已有会话禁止跨项目重绑定。"""
        self.project_root(project)
        session = session or f"continuum:chat:{uuid.uuid4().hex}"
        # 任务会话只能通过 task_turn 进入，不能借普通 chat 绕过容器工具边界。
        if not re.fullmatch(r"continuum:chat:[0-9a-f]{32}", session):
            raise ValueError("chat requires a Host chat session; tasks must use pause/resume")
        self.memory.bind(session, project)
        self.check_sessions(project)
        runtime = ProjectRuntime(self.memory, project, provider or ReferenceProvider(), extractor)
        try:
            # AgentLoop 初始化会补齐默认工具；原地注销实际执行表，同时使 Provider 定义缓存失效。
            # 保留 registry 对象，确保已绑定的方法引用也只见空表；任务入口仍独立安装工具。
            for name in runtime.loop.tools.tool_names:
                runtime.loop.tools.unregister(name)
            await runtime.rescan()
            await runtime.sync()
            result = await runtime.run(session, text)
            if result.error:
                raise RuntimeError(result.error)
            await runtime.sync()
            return {"project_id": project, "session_key": session, "answer": result.content,
                    "memory_sync": runtime.sync_status()}
        finally:
            await runtime.close()

    async def task_turn(self, task_id: str, action: TaskAction, *,
                        provider: LLMProvider | None = None,
                        extractor: Extractor | ProviderExtractor | None = None,
                        environment_factory: EnvironmentFactory | None = None) -> dict:
        """按持久绑定恢复；Host 关闭 Runtime，turn 函数关闭执行环境。"""
        task = self.tasks.load(task_id)
        self.project_root(task.project_id)
        # create 后、绑定前中断也只允许补全记录中既有的 Host 身份。
        self.memory.bind(task.session_key, task.project_id)
        self.check_sessions(task.project_id)
        provider = provider or ScriptedTaskProvider(action)
        runtime = ProjectRuntime(self.memory, task.project_id, provider, extractor,
                                 task_workspace=task.workspace)
        try:
            return await run_task_turn(self.root, task_id, action, provider=provider,
                                       project_runtime=runtime, environment_factory=environment_factory)
        finally:
            await runtime.close()


async def demo_memory(host: ContinuumHost) -> dict:
    """固定 A/B 交错及显式修订；人工候选 oracle 仅用于展示路由和来源。"""
    projects = {name: host.register(name) for name in ("A", "B")}
    facts = {"calculator policy A uses integer sum": False,
             "calculator policy B uses decimal sum": False,
             "修订决定：calculator policy A uses checked integer sum": True}

    async def demo_oracle(role: str, raw: str) -> list[Candidate]:
        """只认可三个公开合成陈述；不作为真实抽取或人工审核证据。"""
        if role != "user" or raw not in facts:
            return []
        return [Candidate("calculator-policy", "decision", raw, raw,
                          "2026-01-01T00:00:00+00:00", revision=facts[raw])]

    events = []
    for name, text in zip(("A", "B", "A"), facts, strict=True):
        events.append(await host.chat(projects[name], text, extractor=demo_oracle))
    answers = {name: await host.chat(project, "calculator policy") for name, project in projects.items()}
    return {"mode": "offline scripted + fixed candidate oracle; no human review or model QA",
            "projects": projects, "events": events, "answers": answers}


def main() -> None:
    """CLI 默认完全离线；真实 Provider 仅经显式 Python 参数注入。"""
    parser = argparse.ArgumentParser(description="Continuum synthetic Host demos (scripted provider)")
    parser.add_argument("--root", type=Path, required=True)
    commands = parser.add_subparsers(dest="command", required=True)
    register = commands.add_parser("project")
    register.add_argument("--name", required=True)
    chat = commands.add_parser("chat")
    chat.add_argument("--project-id", required=True)
    chat.add_argument("--session")
    chat.add_argument("--text", required=True)
    commands.add_parser("demo-memory")
    migrate = commands.add_parser("migrate-sessions")
    migrate.add_argument("--project-id", required=True)
    create = commands.add_parser("create")
    create.add_argument("--project-id", required=True)
    for name in ("pause", "resume", "prepare"):
        command = commands.add_parser(name)
        command.add_argument("--task-id", required=True)
    for name in ("preview", "apply"):
        command = commands.add_parser(name)
        command.add_argument("--delivery-id", required=True)
        if name == "apply":
            command.add_argument("--approve", action="store_true")
    status = commands.add_parser("status")
    identity = status.add_mutually_exclusive_group(required=True)
    identity.add_argument("--task-id")
    identity.add_argument("--delivery-id")
    args = parser.parse_args()
    host = ContinuumHost(args.root)
    try:
        if args.command == "project":
            value = {"project_id": host.register(args.name)}
        elif args.command == "demo-memory":
            value = asyncio.run(demo_memory(host))
        elif args.command == "migrate-sessions":
            value = host.migrate_sessions(args.project_id)
        elif args.command == "chat":
            value = asyncio.run(host.chat(args.project_id, args.text, session=args.session))
        elif args.command == "create":
            value = _task_summary(host.create_task(args.project_id))
        elif args.command in {"pause", "resume"}:
            value = asyncio.run(host.task_turn(args.task_id, args.command))
        elif args.command == "prepare":
            value = prepare_delivery(host.root, args.task_id)
        elif args.command == "preview":
            value = preview_delivery(host.root, args.delivery_id)
        elif args.command == "apply":
            value = apply_delivery(host.root, args.delivery_id, approved=args.approve)
        else:
            value = (_task_summary(host.tasks.load(args.task_id)) if args.task_id
                     else preview_delivery(host.root, args.delivery_id))
        print(json.dumps(value, ensure_ascii=False, indent=2))
    finally:
        host.close()


if __name__ == "__main__":
    main()
