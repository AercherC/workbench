"""协调可信本地候选，审批只推进实际通过验证的 Git 提交。"""

from __future__ import annotations

import argparse
import asyncio
import json
import sqlite3
import subprocess
import tempfile
import time
import uuid
from collections.abc import Iterator
from contextlib import closing, contextmanager
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from filelock import FileLock, Timeout

from nanobot.tasks.candidate_git import (
    commit_tree,
    git,
    git_result,
    project_tree,
    resolve_commit,
    revised_tree,
)
from nanobot.tasks.interfaces import CandidateAnalysis, analyze_candidates
from nanobot.tasks.local import LocalTaskEnvironment, materials_match

if TYPE_CHECKING:
    from nanobot.utils.llm_runtime import LLMRuntime

INTEGRATION_REF = "refs/continuum/integration"
_PROTECTED_INPUTS_CHANGED = ("blocked", "validation_materials_changed", "")


class IntegrationError(ValueError):
    """可向本地操作员或 Gateway 返回的业务错误。"""


@dataclass(frozen=True)
class Delivery:
    """固定候选及其组合验证记录；每次复验生成新的审批身份。"""

    id: str
    repository: str
    owner: str
    base: str
    candidate: str
    combined: str | None
    status: str
    reason: str
    findings: str


class IntegrationHost:
    """SQLite 保存验证和交付意图，Git 专用引用决定当前集成基线。"""

    def __init__(self, state: Path):
        self.state = state.resolve()
        self.state.mkdir(parents=True, exist_ok=True)
        with self._db() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS repositories (
                       path TEXT PRIMARY KEY, verify TEXT NOT NULL)""")
            db.execute("""CREATE TABLE IF NOT EXISTS deliveries (
                       id TEXT PRIMARY KEY, repository TEXT NOT NULL, owner TEXT NOT NULL,
                       base TEXT NOT NULL, candidate TEXT NOT NULL, combined TEXT,
                       status TEXT NOT NULL, reason TEXT NOT NULL, findings TEXT NOT NULL)""")

    @contextmanager
    def _db(self) -> Iterator[sqlite3.Connection]:
        with closing(sqlite3.connect(self.state / "integration.sqlite3")) as db, db:
            db.row_factory = sqlite3.Row
            yield db

    def _lock(self) -> FileLock:
        """仅覆盖引用推进及其结算，候选分析和验证不持有此锁。"""
        return FileLock(str(self.state / "integration.lock"), timeout=0)

    def register(self, root: Path, revision: str, verify: tuple[str, ...], *, protect: tuple[str, ...] = ()) -> str:
        """仅操作员注册仓库与固定 argv，重复注册不能更换验证合同。"""
        if not verify or not all(verify):
            raise IntegrationError("A fixed verification command is required.")
        root = root.resolve()
        if Path(git(root, "rev-parse", "--show-toplevel").decode().strip()).resolve() != root:
            raise IntegrationError("Register the primary repository root.")
        base = resolve_commit(root, revision)
        paths = tuple(Path(path) for path in protect)
        if any(path.anchor or not path.parts or ".." in path.parts for path in paths):
            raise IntegrationError("Protected validation paths must be relative to the repository.")
        command = json.dumps({"argv": verify, "protect": [path.as_posix() for path in paths]})
        with self._lock(), self._db() as db:
            row = db.execute("SELECT verify FROM repositories WHERE path = ?", (str(root),)).fetchone()
            if row and row["verify"] != command:
                raise IntegrationError("This integration already has a fixed verification command.")
            ref_status = git_result(root, "show-ref", "--verify", "--quiet", INTEGRATION_REF)
            if ref_status.returncode == 1:
                if row:
                    raise IntegrationError("The registered integration reference is missing.")
                git(root, "update-ref", "--no-deref", INTEGRATION_REF, base, "0" * len(base))
            else:
                ref_status.check_returncode()
                current = resolve_commit(root, INTEGRATION_REF)
                if not row and current != base:
                    raise IntegrationError("An integration reference already exists at a different revision.")
                base = current
            db.execute("INSERT OR IGNORE INTO repositories VALUES (?, ?)", (str(root), command))
        return base

    def _configuration(self, root: Path) -> tuple[tuple[str, ...], tuple[Path, ...]]:
        with self._db() as db:
            row = db.execute("SELECT verify FROM repositories WHERE path = ?", (str(root),)).fetchone()
        if row is None:
            raise IntegrationError("The selected repository has no registered integration.")
        config = json.loads(row["verify"])
        return tuple(config["argv"]), tuple(Path(path) for path in config["protect"])

    def _set(self, delivery: str, status: str, reason: str = "") -> None:
        with self._db() as db:
            db.execute("UPDATE deliveries SET status = ?, reason = ? WHERE id = ?", (status, reason, delivery))

    def status(self, root: Path, owner: str, delivery: str) -> Delivery:
        """返回拥有该候选的会话可查看的交付结果。"""
        with self._db() as db:
            row = db.execute("SELECT * FROM deliveries WHERE id = ? AND repository = ? AND owner = ?",
                             (delivery, str(root.resolve()), owner)).fetchone()
        if row is None:
            raise IntegrationError("Delivery does not belong to this repository and session.")
        return Delivery(**dict(row))

    def preview(self, delivery: Delivery) -> str:
        """预览相对验证基线的实际提交差异。"""
        if delivery.combined is None:
            return ""
        return git(Path(delivery.repository), "diff", "--no-ext-diff", "--no-textconv",
                   delivery.base, delivery.combined, "--").decode(errors="replace")

    async def compare(self, root: Path, first: str, second: str) -> dict[str, object]:
        """同一棵合并树分别产生静态证据与测试结果，不创建审批记录。"""
        root = root.resolve()
        verify, protect = self._configuration(root)
        started = time.perf_counter()
        analysis = await asyncio.to_thread(analyze_candidates, root, first, second)
        analysis_seconds = time.perf_counter() - started
        result: dict[str, object] = {"analysis": asdict(analysis), "analysis_seconds": analysis_seconds}
        if analysis.tree is not None:
            started = time.perf_counter()
            verification = await self._verify_combination(root, analysis.base, analysis.tree, verify, protect)
            status, reason, _ = verification if verification is not None else _PROTECTED_INPUTS_CHANGED
            result.update(combined_status=status, combined_reason=reason,
                          combined_seconds=time.perf_counter() - started)
        return result

    async def prepare(self, root: Path, owner: str, revision: str) -> tuple[Delivery, CandidateAnalysis, str]:
        """对集成引用的快照运行接口门禁与固定测试，生成独立审批记录。"""
        root = root.resolve()
        verify, protect = self._configuration(root)
        base = resolve_commit(root, INTEGRATION_REF)
        analysis = await asyncio.to_thread(analyze_candidates, root, base, revision)
        delivery, diagnostics = await self._prepare(root, owner, analysis, verify, protect)
        return delivery, analysis, diagnostics

    async def _prepare(self, root: Path, owner: str, analysis: CandidateAnalysis,
                       verify: tuple[str, ...], protect: tuple[Path, ...]) -> tuple[Delivery, str]:
        # 分析的第一侧是本次交付目标；共同祖先只用于归因和离线对照。
        base = analysis.first
        identifier = uuid.uuid4().hex
        combined = None
        diagnostics = ""
        if analysis.tree is None or analysis.findings:
            status, reason = "blocked", "text_conflict" if analysis.tree is None else "interface_conflict"
        elif analysis.base == analysis.second:
            status, reason = "blocked", "already_integrated"
        else:
            try:
                verification = await self._verify_combination(root, base, analysis.tree, verify, protect)
            except (OSError, RuntimeError, subprocess.SubprocessError):
                verification = ("interrupted", "backend_error", "")
            status, reason, diagnostics = verification if verification is not None else _PROTECTED_INPUTS_CHANGED
            if verification is not None:
                # 测试读取固定树对象，交付提交引用同一棵树。
                combined = commit_tree(root, analysis.tree, base, identifier, merge_parent=analysis.second)
        findings = json.dumps([asdict(finding) for finding in analysis.findings], ensure_ascii=True)
        delivery = Delivery(identifier, str(root), owner, base, analysis.second, combined, status, reason, findings)
        with self._db() as db:
            db.execute("INSERT INTO deliveries VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)", tuple(asdict(delivery).values()))
        return delivery, diagnostics

    @staticmethod
    def _protected_changed(root: Path, base: str, tree: str, protect: tuple[Path, ...]) -> bool:
        """操作员声明的测试文件或目录必须沿用基线版本。"""
        if not protect:
            return False
        raw = git(root, "diff", "--name-only", "--no-renames", "-z", base, tree, "--")
        paths = (Path(path.decode()) for path in raw.split(b"\0") if path)
        return any(path.is_relative_to(scope) for path in paths for scope in protect)

    async def repair(self, root: Path, owner: str, identifier: str, runtime: LLMRuntime) -> tuple[Delivery, str]:
        """在冻结的组合树上修订消费方文件，再独立验证新的候选。"""
        from nanobot.tasks.integration_repair import repair_tree

        root = root.resolve()
        original = self.status(root, owner, identifier)
        if original.status != "blocked" or original.reason != "interface_conflict":
            raise IntegrationError("This delivery has no repairable interface conflict.")
        if original.base != resolve_commit(root, INTEGRATION_REF):
            raise IntegrationError("The integration base advanced. Prepare the original candidate again.")
        verify, protect = self._configuration(root)
        analysis = await asyncio.to_thread(analyze_candidates, root, original.base, original.candidate)
        if analysis.tree is None or not analysis.findings or any(
            item.consumer != original.candidate for item in analysis.findings
        ):
            raise IntegrationError("The conflict requires a manual change on the original branch.")
        try:
            with tempfile.TemporaryDirectory(dir=self.state) as temporary:
                workspace = Path(temporary).resolve()
                materials = project_tree(root, analysis.tree, workspace)
                updates = await repair_tree(workspace, materials, original, analysis, verify, runtime)
        except ValueError as error:
            raise IntegrationError(str(error)) from error
        if not updates:
            raise IntegrationError("The repair produced no submitted changes.")
        # 修订挂在 B 的分支上，复验时仍可把 A 的定义变化归因给 A。
        tree = revised_tree(root, original.candidate, updates)
        revision = commit_tree(root, tree, original.candidate, uuid.uuid4().hex)
        repaired = await asyncio.to_thread(analyze_candidates, root, original.base, revision)
        return await self._prepare(root, owner, repaired, verify, protect)

    async def _verify_combination(self, root: Path, base: str, tree: str, verify: tuple[str, ...],
                                  protect: tuple[Path, ...]) -> tuple[str, str, str] | None:
        """对照与交付使用同一验证路径；输入变更时返回 None，表示命令未启动。"""
        if self._protected_changed(root, base, tree, protect):
            return None
        return await self._verify(root, tree, verify)

    async def _verify(self, root: Path, tree: str, verify: tuple[str, ...]) -> tuple[str, str, str]:
        """验证冻结树，测试输出仅返回当前调用方。"""
        with tempfile.TemporaryDirectory(dir=self.state) as temporary:
            workspace = Path(temporary).resolve()
            try:
                materials = project_tree(root, tree, workspace)
            except ValueError:
                return "blocked", "unsupported_tree", ""
            env = LocalTaskEnvironment(workspace, (), verify)
            result = await env.verify_once()
            if env.interruption_reason:
                return "interrupted", env.interruption_reason, ""
            if not materials_match(workspace, materials):
                return "blocked", "validation_materials_changed", ""
            if result.exit_code == 0 and not result.is_error:
                return "verified", "", ""
            return "blocked", "tests_failed", str(result).replace(str(workspace), "<validation>")

    def approve(self, root: Path, owner: str, identifier: str) -> Delivery:
        """仅推进本次审批；未结算的写回由原会话显式重试。"""
        root = root.resolve()
        with self._lock():
            delivery = self.status(root, owner, identifier)
            if delivery.status in {"applied", "stale"}:
                return delivery
            if delivery.status not in {"verified", "applying"}:
                raise IntegrationError("Delivery has no current successful verification.")
            with self._db() as db:
                pending = db.execute("SELECT id FROM deliveries WHERE repository = ? AND status = 'applying'",
                                     (str(root),)).fetchone()
            if pending and pending["id"] != identifier:
                raise IntegrationError("A previous approval must finish before advancing the integration reference.")
            self._apply(root, delivery)
            return self.status(root, owner, identifier)

    def _apply(self, root: Path, delivery: Delivery) -> None:
        """重试只重放已批准的提交；已观察到相同结果时只结算状态。"""
        current = resolve_commit(root, INTEGRATION_REF)
        if delivery.status == "applying" and current == delivery.combined:
            self._set(delivery.id, "applied")
            return
        if current != delivery.base:
            self._set(delivery.id, "stale", "base_advanced")
            return
        assert delivery.combined is not None
        self._set(delivery.id, "applying")
        updated = git_result(root, "update-ref", "--no-deref", INTEGRATION_REF, delivery.combined, delivery.base)
        if updated.returncode:
            current = resolve_commit(root, INTEGRATION_REF)
            if current != delivery.base and current != delivery.combined:
                self._set(delivery.id, "stale", "base_advanced")
                return
            if current != delivery.combined:
                raise IntegrationError("Git did not advance the reference; retry the same approval.")
        self._set(delivery.id, "applied")


def main() -> None:
    """本地操作员可用 CLI 注册、对照检查并显式批准候选。"""
    from nanobot.tasks.host import home

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repository", type=Path)
    parser.add_argument("--state", type=Path, default=home() / "integration")
    commands = parser.add_subparsers(dest="operation", required=True)
    register = commands.add_parser("register")
    register.add_argument("--protect", action="append", default=[])
    register.add_argument("base")
    register.add_argument("verify", nargs=argparse.REMAINDER)
    for operation, argument in (("prepare", "revision"), ("status", "delivery"), ("approve", "delivery")):
        commands.add_parser(operation).add_argument(argument)
    compare = commands.add_parser("compare")
    compare.add_argument("first")
    compare.add_argument("second")
    args = parser.parse_args()
    host = IntegrationHost(args.state)
    try:
        if args.operation == "register":
            result = {"base": host.register(args.repository, args.base, tuple(args.verify), protect=tuple(args.protect))}
        elif args.operation == "prepare":
            delivery, analysis, diagnostics = asyncio.run(host.prepare(args.repository, "operator", args.revision))
            result = {**asdict(delivery), "analysis": asdict(analysis), "diagnostics": diagnostics,
                      "diff": host.preview(delivery)}
        elif args.operation == "compare":
            result = asyncio.run(host.compare(args.repository, args.first, args.second))
        else:
            operation = host.approve if args.operation == "approve" else host.status
            delivery = operation(args.repository, "operator", args.delivery)
            result = {**asdict(delivery), "diff": host.preview(delivery)}
    except (ValueError, subprocess.CalledProcessError, Timeout) as error:
        parser.exit(1, f"{error}\n")
    print(json.dumps(result, ensure_ascii=True))


if __name__ == "__main__":
    main()
