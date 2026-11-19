"""可信本地 Git 项目任务：Host 冻结规格、候选验证及单文件批准应用。"""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import shutil
import sqlite3
import stat
import tempfile
import uuid
from collections.abc import Awaitable
from contextlib import closing, contextmanager, nullcontext
from dataclasses import asdict, dataclass
from difflib import unified_diff
from pathlib import Path
from typing import Any, Callable, NotRequired, TypedDict

from filelock import FileLock

from nanobot.config.paths import get_data_dir
from nanobot.nanobot import Nanobot
from nanobot.providers.base import LLMProvider
from nanobot.session.manager import SessionManager, SessionPolicy
from nanobot.tasks.candidate_git import git
from nanobot.tasks.local import LocalTaskEnvironment, materials_match
from nanobot.tasks.observation import OBSERVATION, Observation, TaskMetrics
from nanobot.tasks.results import TaskToolResult
from nanobot.utils.atomic_file import replace_atomic
from nanobot.utils.llm_runtime import LLMRuntime, runtime_from_provider_snapshot

EnvironmentFactory = Callable[[Path, tuple[str, ...]], LocalTaskEnvironment]


@dataclass(frozen=True)
class TaskSpec:
    """操作员注册的最小规格；任务创建时冻结，模型和客户端不能改写。"""

    base: str
    edit_path: str
    goal: str
    verify: tuple[str, ...]
    mode: str = "trusted-local-v1"

    @classmethod
    def parse(cls, value: str) -> TaskSpec:
        """持久 JSON 恢复 argv，旧容器状态必须明确拒绝。"""
        data = json.loads(value)
        if data.get("mode") != "trusted-local-v1":
            raise TaskError("Legacy task requires inspection; create a new trusted local task.")
        # 旧登记和冻结任务可以继续加载，已撤销的配置项无需迁移数据库。
        data.pop("learning_check", None)
        data["verify"] = tuple(data["verify"])
        return cls(**data)


class TaskError(ValueError):
    """可向用户展示的固定业务错误；SDK/配置原始异常不得直接展示。"""


class TaskBinding(TypedDict):
    """入口在可信工作区与当前会话之间建立的操作归属。"""

    project: Path
    owner: str


class VerificationEvidence(TypedDict):
    """绑定到本次运行与冻结候选的独立验证事实。"""

    candidate_digest: str
    run_id: str
    command: list[str]
    passed: bool
    reason: str
    exit_code: NotRequired[int | None]


@dataclass(frozen=True)
class VerificationResult:
    """验证事实与仅供当前闭环使用的失败诊断。"""

    evidence: VerificationEvidence
    diagnostics: str = ""


def home() -> Path:
    """业务状态位于实例数据目录，不暴露给任务工具。"""
    return get_data_dir() / "task-host"


def task_runtime_factory(runtime: LLMRuntime) -> Callable[[], LLMRuntime]:
    """冻结会话选中的模型设置，为每个任务片段创建独立的 Provider。"""
    from nanobot.config.loader import load_config, resolve_config_env_vars
    from nanobot.providers.factory import build_provider_snapshot

    config = resolve_config_env_vars(load_config())
    preset = config.resolve_preset(runtime.model_preset).model_copy(update={
        "model": runtime.model, "temperature": runtime.generation.temperature,
        "max_tokens": runtime.generation.max_tokens,
        "reasoning_effort": runtime.generation.reasoning_effort,
        "context_window_tokens": runtime.context_window_tokens,
    })

    def build() -> LLMRuntime:
        """任务片段结束时释放此 Provider，聊天 Provider 继续可用。"""
        return runtime_from_provider_snapshot(build_provider_snapshot(config, preset=preset))

    return build


def _replace_delivery(target: Path, candidate: bytes) -> None:
    """先写同目录临时文件，再发布冻结字节；失败时原文件仍完整。"""
    mode = stat.S_IMODE(target.stat().st_mode)
    with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as stream:
        temporary = Path(stream.name)
        try:
            stream.write(candidate)
            stream.flush()
            os.fsync(stream.fileno())
            stream.close()
            temporary.chmod(mode)
            replace_atomic(temporary, target)
        finally:
            stream.close()
            temporary.unlink(missing_ok=True)


class TaskHost:
    """SQLite 是任务、冻结候选与批准事实源；Session 仍由原生管理器保存。"""

    def __init__(self, root: Path, *, observation: Observation = OBSERVATION):
        self.root = root.expanduser().resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.observation = observation
        with self.db() as db:
            db.execute("CREATE TABLE IF NOT EXISTS projects (id TEXT PRIMARY KEY, path TEXT UNIQUE NOT NULL)")
            db.execute("""CREATE TABLE IF NOT EXISTS tasks (
                id TEXT PRIMARY KEY, project TEXT NOT NULL, session TEXT NOT NULL, owner TEXT NOT NULL,
                status TEXT NOT NULL, run TEXT, candidate BLOB, digest TEXT, result TEXT NOT NULL,
                target_baseline BLOB)""")
            # 仅增加可空规格列；旧任务保留候选/批准数据，但不能切换执行语义。
            for table in ("projects", "tasks"):
                if "spec" not in {row[1] for row in db.execute(f"PRAGMA table_info({table})")}:
                    db.execute(f"ALTER TABLE {table} ADD COLUMN spec TEXT")

    def _worktree_lock(self, project: Path) -> FileLock:
        """同一工作树的执行、注册与审批互斥；其他项目可独立推进。"""
        # 注册目录可以位于仓库子目录，按 Git 工作树归并共享同一批文件的操作。
        root = git(project, "rev-parse", "--show-toplevel").decode("utf-8").removesuffix("\n")
        identity = os.path.normcase(str(Path(root).resolve()))
        name = hashlib.sha256(os.fsencode(identity)).hexdigest()
        return FileLock(str(self.root / f"project-{name}.lock"), timeout=0)

    def _project_lock(self, project: Path) -> FileLock:
        """仅对操作员已登记的目录调用 Git 解析工作树。"""
        return self._worktree_lock(Path(self._project(project)["path"]))

    @contextmanager
    def db(self):
        """短事务自动提交并关闭；不额外写运行报告。"""
        with closing(sqlite3.connect(self.root / "host.sqlite3")) as db, db:
            db.row_factory = sqlite3.Row
            yield db

    def register(self, project: Path, *, edit_path: str, goal: str, verify: tuple[str, ...]) -> str:
        """终端操作员授权本机执行项目代码；argv 不能由模型覆盖。"""
        project = project.expanduser().resolve()
        with self._worktree_lock(project):
            base = git(project, "rev-parse", "HEAD").decode().strip()
            if git(project, "status", "--porcelain", "--untracked-files=no").strip():
                raise TaskError("project baseline has tracked changes")
            path = Path(edit_path)
            if (path.is_absolute() or ".." in path.parts or not path.parts
                    or (project / path).resolve() != project / path
                    or not (project / path).is_file()):
                raise TaskError("edit file must be an existing regular project file")
            relative = path.as_posix()
            # NUL 分隔保留中文、空格及换行路径，不依赖操作员的 core.quotePath 配置。
            if relative not in git(project, "ls-files", "-z").decode("utf-8").split("\0"):
                raise TaskError("edit file must be tracked")
            if not goal.strip() or not verify or not all(verify):
                raise TaskError("goal and verification argv are required")
            spec = TaskSpec(base, relative, goal, verify)
            with self.db() as db:
                row = db.execute("SELECT id FROM projects WHERE path=?", (str(project),)).fetchone()
                identity = row[0] if row else uuid.uuid4().hex
                db.execute("INSERT INTO projects (id,path,spec) VALUES (?,?,?) "
                           "ON CONFLICT(path) DO UPDATE SET spec=excluded.spec",
                           (identity, str(project), json.dumps(asdict(spec))))
        return identity

    @staticmethod
    def registered_goal(root: Path, project: Path) -> str | None:
        """聊天提示只读注册目标，数据库不存在时不创建目录或执行迁移。"""
        database = root.resolve() / "host.sqlite3"
        if not database.is_file():
            return None
        with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as db:
            row = db.execute("SELECT spec FROM projects WHERE path=?", (str(project.resolve()),)).fetchone()
        return TaskSpec.parse(row[0]).goal if row and row[0] is not None else None

    def _project(self, path: Path) -> sqlite3.Row:
        """工作区选择只解析既有可信映射，不能赋予新权限。"""
        with self.db() as db:
            row = db.execute("SELECT * FROM projects WHERE path=?", (str(path.resolve()),)).fetchone()
        if row is None:
            raise TaskError("workspace is not registered by the Host")
        return row

    def load(self, task_id: str, *, project: Path, owner: str) -> dict[str, Any]:
        """任务 ID、可信项目与提交会话必须同时匹配，禁止跨会话审批。"""
        with self.db() as db:
            row = db.execute(
                "SELECT tasks.* FROM tasks JOIN projects ON projects.id=tasks.project "
                "WHERE tasks.id=? AND projects.path=? AND tasks.owner=?",
                (task_id, str(project.resolve()), owner),
            ).fetchone()
        return self._require_task(row)

    @staticmethod
    def _require_task(row: sqlite3.Row | None) -> dict[str, Any]:
        """把已按归属查询的记录转换为可操作的任务快照。"""
        if row is None:
            raise TaskError("task does not belong to this project/session")
        if row["spec"] is None:
            raise TaskError("Legacy task requires inspection; create a new trusted local task.")
        return dict(row)

    def workspace(self, task_id: str, name: str = "workspace") -> Path:
        """路径只来自已加载的 Host ID，不接受模型或客户端路径。"""
        return self.root / "tasks" / task_id / name

    def _update(self, task_id: str, **fields: Any) -> None:
        """仅内部固定字段更新持久状态。"""
        with self.db() as db:
            db.execute(f"UPDATE tasks SET {','.join(key + '=?' for key in fields)} WHERE id=?",
                       (*fields.values(), task_id))

    def _save(self, task: dict[str, Any], **fields: Any) -> None:
        """锁内复用已授权的任务记录，数据库提交成功后才推进本地快照。"""
        self._update(task["id"], **fields)
        task.update(fields)

    def create(self, project: Path, owner: str) -> dict[str, Any]:
        """从 git 对象库投影已跟踪基线；不复制 .git、未跟踪凭据或控制侧状态。"""
        with self._project_lock(project):
            task_id = uuid.uuid4().hex
            task = self._create(self._project(project), owner, task_id=task_id)
            return self._preview(task)

    def _create(
        self, registration: sqlite3.Row, owner: str, *, task_id: str, expected_goal: str | None = None,
    ) -> dict[str, Any]:
        """在项目锁内建立一次任务所需的冻结基线与工作副本。"""
        project = Path(registration["path"])
        if registration["spec"] is None:
            raise TaskError("Register a trusted local project specification first.")
        spec = TaskSpec.parse(registration["spec"])
        if expected_goal is not None and spec.goal != expected_goal:
            raise TaskError("The registered goal changed. Ask the user to submit a fresh request.")
        if (git(project, "rev-parse", "HEAD").decode().strip() != spec.base
                or git(project, "status", "--porcelain", "--untracked-files=no").strip()):
            raise TaskError("project baseline changed")
        initial = self.workspace(task_id, "initial")
        initial.mkdir(parents=True)
        for raw in git(project, "ls-tree", "-rz", spec.base).split(b"\0"):
            if not raw:
                continue
            header, filename = raw.split(b"\t", 1)
            mode, _kind, object_id = header.split()
            relative = filename.decode("utf-8")
            path = Path(relative)
            # 固定源码投影不承载链接或凭据材料；不遍历用户工作树。
            if mode != b"100644" and mode != b"100755":
                continue
            if path.is_absolute() or ".." in path.parts or any(
                part in {".git", ".nanobot", ".env", "credentials", "secrets"} for part in path.parts
            ) or path.suffix in {".pem", ".key"}:
                continue
            target = initial / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(git(project, "cat-file", "blob", object_id.decode()))
            target.chmod(int(mode, 8) & 0o777)
        shutil.copytree(initial, self.workspace(task_id))
        with self.db() as db:
            db.execute(
                "INSERT INTO tasks (id,project,session,owner,status,result,target_baseline,spec) "
                "VALUES (?,?,?,?, 'ready','{}',?,?)",
                (task_id, registration["id"], f"task:{task_id}", owner,
                 (project / spec.edit_path).read_bytes(), registration["spec"]),
            )
            return dict(db.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone())

    async def run_autonomously(
        self, *, project: Path, owner: str, runtime_factory: Callable[[], LLMRuntime],
        max_rounds: int = 3, timeout_seconds: float = 300,
        environment_factory: EnvironmentFactory | None = None,
        request_id: str | None = None,
        expected_goal: str | None = None,
    ) -> dict[str, Any]:
        """一次提交冻结任务并运行到独立验证通过或明确终态。

        max_rounds 限制修复片段数，timeout_seconds 约束任务创建后的执行与验证。
        runtime_factory 每轮提供一个任务专用 Provider，由本轮释放。
        request_id 由 Gateway 提供，同一请求的重复调用只读现有任务结果。
        expected_goal 绑定 Agent 判断意图时看到的注册目标，变更后须重新提交。
        """
        if max_rounds < 1 or not 0 < timeout_seconds < float("inf"):
            raise TaskError("autonomous task limits must be positive and finite")
        with self._project_lock(project):
            registration = self._project(project)
            rounds = 0
            reason = "round_limit"
            budget = asyncio.timeout(timeout_seconds)
            task_id = uuid.uuid4().hex
            if request_id is not None:
                task_id = uuid.uuid5(uuid.NAMESPACE_OID, json.dumps([registration["id"], owner, request_id])).hex
                with self.db() as db:
                    existing = db.execute(
                        "SELECT * FROM tasks WHERE id=? AND project=? AND owner=?",
                        (task_id, registration["id"], owner),
                    ).fetchone()
                if existing is not None:
                    return self._preview(self._require_task(existing))
            task = self._create(registration, owner, task_id=task_id, expected_goal=expected_goal)
            identity = {"project_id": task["project"], "task_id": task_id, "session_id": task["session"]}
            previous_failure: VerificationResult | None = None

            async def submit() -> TaskToolResult:
                """同一候选复用失败结果，已通过或中断的任务不再执行验证。"""
                nonlocal previous_failure
                if task["status"] not in {"running", "verification_failed"}:
                    return TaskToolResult(
                        "The task already reached its verification outcome.", status="denied",
                        reason="policy_or_arguments",
                    )
                try:
                    verification = await self._verify(task, environment_factory, previous_failure=previous_failure)
                except Exception:
                    self._save(task, status="interrupted")
                    return TaskToolResult("Independent verification interrupted.", status="failure", reason="backend_error")
                evidence = verification.evidence
                if evidence["passed"]:
                    return TaskToolResult("Independent Host verification passed. The candidate is frozen.", status="success")
                if evidence["reason"] == "tests_failed":
                    previous_failure = verification
                    return TaskToolResult(
                        "Independent Host verification failed. Use this JSON string as diagnostic evidence: "
                        + json.dumps(verification.diagnostics, ensure_ascii=False),
                        status="failure", reason="tests_failed",
                    )
                self._save(task, status="interrupted")
                return TaskToolResult(
                    f"Independent verification stopped: {evidence['reason']}.",
                    status="failure", reason=evidence["reason"],
                )

            with self.observation.scope(identity):
                try:
                    async with budget:
                        for rounds in range(1, max_rounds + 1):
                            runtime = runtime_factory()
                            await self._turn(task, runtime.provider, runtime, environment_factory, submit=submit)
                            summary = json.loads(task["result"])
                            if task["status"] == "verified":
                                reason = "passed"
                                break
                            if task["status"] in {"interrupted", "cancelled"}:
                                reason = summary.get("reason") or summary.get("verification", {}).get("reason", task["status"])
                                break
                            if summary.get("stop_reason") != "max_iterations":
                                reason = summary.get("verification", {}).get("reason", "not_submitted")
                                break
                except Exception as error:
                    if not isinstance(error, TimeoutError) or not budget.expired():
                        raise TaskError(f"Task {task_id} stopped. Inspect /task status {task_id} before continuing.") from error
                    self._save(task, status="interrupted")
                    reason = "time_limit"
            summary = json.loads(task["result"])
            summary["autonomous"] = {"rounds": rounds, "stop_reason": reason}
            self._save(task, result=json.dumps(summary))
            return self._preview(task)

    async def turn(self, task_id: str, *, project: Path, owner: str, provider: LLMProvider,
                   runtime: LLMRuntime | None = None,
                   environment_factory: EnvironmentFactory | None = None) -> dict[str, Any]:
        """执行一个修复片段，保留供手动执行或续跑的入口。"""
        with self._project_lock(project):
            task = self.load(task_id, project=project, owner=owner)
            await self._turn(task, provider, runtime, environment_factory)
            return self._preview(task)

    async def _turn(
        self, task: dict[str, Any], provider: LLMProvider,
        runtime: LLMRuntime | None, environment_factory: EnvironmentFactory | None,
        *, submit: Callable[[], Awaitable[TaskToolResult]] | None = None,
    ) -> None:
        """在持有项目锁时运行一个片段，模型终答仅代表片段结束。"""
        task_id = task["id"]
        spec = TaskSpec.parse(task["spec"])
        if task["status"] not in {"ready", "paused", "verification_failed"}:
            raise TaskError("task cannot resume; interrupted work requires explicit inspection")
        workspace = self.workspace(task_id)
        manager = SessionManager(workspace, sessions_root=self.root / "sessions" / task_id)
        if task["status"] != "ready" and manager.get_existing(task["session"]) is None:
            raise TaskError("persisted task Session is missing")
        run = uuid.uuid4().hex
        self._save(task, status="running", run=run, candidate=None, digest=None, result="{}")
        identity = {"project_id": task["project"], "task_id": task_id,
                    "session_id": task["session"], "run_id": run}
        metrics = TaskMetrics(self.observation, identity)
        environment = (environment_factory(workspace, (spec.edit_path,)) if environment_factory
                       else LocalTaskEnvironment(workspace, (spec.edit_path,), spec.verify))

        async def submit_and_settle() -> TaskToolResult:
            """终态冻结后封闭候选工具，连同同批次的后续写入一起拒绝。"""
            assert submit is not None
            result = await submit()
            if task["status"] in {"verified", "interrupted"}:
                environment.active = False
            return result

        loop = environment.create_loop(
            provider, runtime=runtime, sessions=manager,
            submit=submit_and_settle if submit is not None else None,
        )
        bot = Nanobot(loop)
        # 会话是唯一正文恢复存储；运行日志不重复输出工具或模型正文。
        usage = None
        stop_reason = None
        status = "interrupted"
        try:
            manager.save(manager.get_or_create(task["session"]))
            await loop.sessions.state.set_policy(task["session"], SessionPolicy(log_content=False))
            with (self.observation.scope(identity) if submit is None else nullcontext()):
                await environment.start()
                prompt = (
                    f"{spec.goal}\nOnly edit {spec.edit_path}\n"
                    "Continue from persisted tool results; do not repeat completed edits."
                )
                result = await bot.run(prompt, session_key=task["session"], hooks=[metrics])
                if result.error and task["status"] != "verified":
                    raise RuntimeError("agent execution failed")
                usage = asdict(result.usage) if result.usage else None
                stop_reason = result.stop_reason
            # 模型终答不能覆盖执行层的未知副作用或已失效执行环境。
            status = "interrupted" if environment.interruption_reason else (
                task["status"] if task["status"] in {"verified", "verification_failed", "interrupted"} else "paused"
            )
        except BaseException as error:
            status = "cancelled" if isinstance(error, asyncio.CancelledError) else "interrupted"
            raise
        finally:
            try:
                try:
                    await bot.aclose()
                finally:
                    await environment.aclose()
            except BaseException:
                status = "interrupted"
                raise
            finally:
                summary = metrics.summary()
                if submit is not None:
                    verification = json.loads(task["result"]).get("verification")
                    if verification is not None:
                        summary["verification"] = verification
                if environment.interruption_reason:
                    summary["reason"] = environment.interruption_reason
                summary.update(model=runtime.model if runtime else provider.get_default_model(),
                               usage=usage, stop_reason=stop_reason,
                               usage_source="unknown" if usage is None else
                               "estimated" if usage["estimated_tokens"] else "reported")
                self._save(task, status=status, result=json.dumps(summary))
                self.observation.event("task-turn", {**identity, **summary, "outcome": status})

    async def verify(self, task_id: str, *, project: Path, owner: str,
                     environment_factory: EnvironmentFactory | None = None) -> dict[str, Any]:
        """独立验证已完成的手动执行片段，保留现有验证入口。"""
        with self._project_lock(project):
            task = self.load(task_id, project=project, owner=owner)
            if task["status"] != "paused":
                raise TaskError("only a completed turn can be verified")
            await self._verify(task, environment_factory)
            return self._preview(task)

    async def _verify(
        self, task: dict[str, Any], environment_factory: EnvironmentFactory | None,
        *, previous_failure: VerificationResult | None = None,
    ) -> VerificationResult:
        """验证冻结候选；同一闭环中的原样候选可复用已知失败的验证证据。"""
        task_id = task["id"]
        spec = TaskSpec.parse(task["spec"])
        initial, workspace = self.workspace(task_id, "initial"), self.workspace(task_id)
        source = workspace / spec.edit_path
        if source.resolve() != source or not source.is_file():
            raise TaskError("candidate is not a regular allowed file")
        candidate = source.read_bytes()
        # 执行前保存可信基线字节，不能从验证命令运行后的副本反推预期材料。
        materials = {path.relative_to(initial): path.read_bytes() for path in initial.rglob("*")
                     if path.is_file() and path.relative_to(initial).as_posix() != spec.edit_path}
        if not materials_match(workspace, materials):
            raise TaskError("protected baseline changed")
        materials[Path(spec.edit_path)] = candidate
        digest = hashlib.sha256(candidate).hexdigest()
        summary = json.loads(task["result"])
        if previous_failure is not None and previous_failure.evidence["candidate_digest"] == digest:
            self._save(task, status="verification_failed", candidate=candidate, digest=digest,
                       result=json.dumps({**summary, "verification": previous_failure.evidence}))
            # 候选未变只说明无需重跑检查，仍让模型根据失败证据决定怎么推进。
            marker = "Candidate unchanged. The Host reused the previous failed verification."
            diagnostic = previous_failure.diagnostics.removeprefix(marker + "\n")
            return VerificationResult(previous_failure.evidence, f"{marker}\n{diagnostic}")
        self._save(task, status="verifying", candidate=candidate, digest=digest)
        status = "verification_failed"
        diagnostics = ""
        result: VerificationEvidence = {
            "candidate_digest": digest, "run_id": task["run"], "command": list(spec.verify),
            "passed": False, "reason": "backend_error",
        }
        try:
            with tempfile.TemporaryDirectory(dir=self.root) as temporary:
                validation = Path(temporary) / "validation"
                shutil.copytree(initial, validation)
                (validation / spec.edit_path).write_bytes(candidate)
                env = (environment_factory(validation, ()) if environment_factory
                       else LocalTaskEnvironment(validation, (), spec.verify))
                outcome = await env.verify_once()
                result["exit_code"] = outcome.exit_code
                # 清理完成后才绑定结果；退出零也不能证明被改写的输入验证了冻结候选。
                if env.interruption_reason:
                    status = "interrupted"
                    result["reason"] = env.interruption_reason
                elif not materials_match(validation, materials):
                    result["reason"] = "validation_materials_changed"
                elif outcome.exit_code == 0 and not outcome.is_error:
                    status = "verified"
                    result.update(passed=True, reason="passed")
                elif outcome.exit_code is not None and outcome.exit_code > 0 and outcome.reason == "nonzero_exit":
                    result["reason"] = "tests_failed"
                    # 进程管理器已限制输出大小；屏蔽临时验证目录，仅把诊断交给下一轮。
                    diagnostics = str(outcome).replace(str(validation), "<validation>")
                else:
                    status = "interrupted"
        except BaseException as error:
            status = "interrupted"
            result.update(passed=False, reason="cancelled" if isinstance(error, asyncio.CancelledError) else "backend_error")
            raise
        finally:
            self._save(task, status=status, result=json.dumps({**summary, "verification": result}))
            self.observation.event("task-verification", {
                "project_id": task["project"], "task_id": task_id, "session_id": task["session"],
                "delivery_id": digest, **result,
            })
        return VerificationResult(result, diagnostics)

    def preview(self, task_id: str, *, project: Path, owner: str) -> dict[str, Any]:
        """预览只读冻结候选与基线；从不写原项目。"""
        return self._preview(self.load(task_id, project=project, owner=owner))

    def _preview(self, task: dict[str, Any]) -> dict[str, Any]:
        """从已经核对归属的记录投影结果与冻结差异。"""
        task_id = task["id"]
        spec = TaskSpec.parse(task["spec"])
        baseline = (self.workspace(task_id, "initial") / spec.edit_path).read_bytes()
        candidate = task["candidate"]
        diff = "" if candidate is None else "".join(unified_diff(
            baseline.decode().splitlines(True), candidate.decode().splitlines(True),
            fromfile="a/" + spec.edit_path, tofile="b/" + spec.edit_path))
        return {"task_id": task_id, "project_id": task["project"], "session": task["session"],
                "mode": spec.mode, "goal": spec.goal, "edit_path": spec.edit_path,
                "verify": list(spec.verify),
                "status": task["status"], "delivery_id": task["digest"],
                "result": json.loads(task["result"]), "diff": diff}

    def approve(self, task_id: str, *, project: Path, owner: str, delivery_id: str) -> dict[str, Any]:
        """可信用户独立批准预览身份；在原项目基线冲突时拒绝，不自动合并或重跑。"""
        with self._project_lock(project):
            task = self.load(task_id, project=project, owner=owner)
            spec = TaskSpec.parse(task["spec"])
            if not delivery_id or task["digest"] != delivery_id:
                raise TaskError("approval does not match frozen delivery")
            if task["status"] == "applied":
                return self._preview(task)
            if task["status"] not in {"verified", "applying"}:
                raise TaskError("delivery has no successful independent verification")
            project = project.resolve()
            target = project / spec.edit_path
            # 检查所有已跟踪材料；仅 SHA 不能识别未提交修改。
            baseline = task["target_baseline"]
            identity = {"project_id": task["project"], "task_id": task_id,
                        "session_id": task["session"], "run_id": task["run"], "delivery_id": delivery_id}
            candidate = task["candidate"]
            changed = set(git(project, "diff", "--name-only", "-z", spec.base).split(b"\0")) - {b""}
            current = target.read_bytes() if target.resolve() == target and target.is_file() else None
            retrying = task["status"] == "applying"
            already_written = retrying and current == candidate and changed <= {spec.edit_path.encode("utf-8")}
            still_baseline = current == baseline and not changed
            if (git(project, "rev-parse", "HEAD").decode().strip() != spec.base
                    or not (already_written or still_baseline)):
                self.observation.event("task-delivery", {**identity, "outcome": "denied", "reason": "target_changed"})
                raise TaskError("target baseline changed")
            if not already_written:
                if not retrying:
                    # 先持久化已批准候选的写回意图，重试只处理同一候选。
                    self._save(task, status="applying")
                _replace_delivery(target, candidate)
            self._save(task, status="applied")
            self.observation.event("task-delivery", {**identity, "outcome": "applied"})
            return self._preview(task)


def main() -> None:
    """仅终端操作员注册可信工作区；Provider 由现有 WebUI 会话显式选取。"""
    parser = argparse.ArgumentParser(description="Register a trusted local Git project; verification executes project code on this machine")
    parser.add_argument("project", type=Path)
    parser.add_argument("--home", type=Path, help="Use the same instance home as the Gateway")
    parser.add_argument("--edit-path", required=True)
    parser.add_argument("--goal", required=True)
    parser.add_argument("--verify", nargs=argparse.REMAINDER, required=True, help="Fixed argv; put this option last")
    args = parser.parse_args()
    if args.home is not None:
        from nanobot.config.home import set_home_path

        set_home_path(args.home)
    print(TaskHost(home()).register(args.project, edit_path=args.edit_path, goal=args.goal,
                                    verify=tuple(args.verify)))


if __name__ == "__main__":
    main()

