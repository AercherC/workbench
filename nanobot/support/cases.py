"""持久化工单证据与可复核草稿，业务状态独立于对话历史。"""

import json
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal
from uuid import uuid4

from pydantic import AliasChoices, BaseModel, Field

from nanobot.support.evidence import IssueEvidence, RequestEvidence, SupportError
from nanobot.support.github import issue_marker
from nanobot.support.issue_draft import IssueDraftFields

Decision = Literal["ask_customer", "link_issue", "draft_issue"]


class _EvidenceSnapshot(BaseModel):
    """当前工单证据，后续补充只更新该快照。"""

    request_id: str | None
    request: RequestEvidence | None
    # 兼容已保存的 SQLite 快照，后续统一返回不区分开放或关闭的候选。
    issue_candidates: list[IssueEvidence] = Field(
        validation_alias=AliasChoices("issue_candidates", "recent_open_issues"),
    )


class IssuePreview(BaseModel):
    """供用户预览和确认的冻结标题与正文。"""

    title: str
    body: str


class _StoredIssuePreview(BaseModel):
    """旧草稿继续可读，补齐结构化字段后可确认。"""

    issue_preview: IssuePreview | None = None


class DraftReview(BaseModel):
    """后端生成的复核内容，命令始终指向同一工单和版本。"""

    case_id: str
    revision: int
    repository: str
    title: str
    body: str
    confirmed_at: str | None

    @property
    def confirm_command(self) -> str:
        return f"/support confirm {self.case_id} {self.revision}"

    def render(self) -> str:
        """用代码块原样展示标题和正文，确认提示在独立段落。"""
        content = f"{self.title}\n\n{self.body}"
        fence = "```"
        while fence in content:
            fence += "`"
        action = "此版本已确认，使用同一命令查看交付结果。" if self.confirmed_at else "确认此版本"
        return (f"目标仓库 `{self.repository}`\n\n工单 {self.case_id} · 版本 {self.revision}\n\n"
                f"{fence}text\n{content}\n{fence}\n\n{action}\n\n`{self.confirm_command}`")


@dataclass(frozen=True)
class IssueDelivery:
    """数据库决定是否允许首次发送，或只允许核对既有尝试。"""

    case_id: str
    revision: int
    preview: IssuePreview
    state: Literal["send", "reconcile", "published"]
    issue_number: int | None


class SupportCases:
    """按会话身份保存请求证据，草稿版本保留审核时的完整快照。"""

    def __init__(self, database: Path, owner: str, repository: str) -> None:
        self.database = database
        self.owner = owner
        self.repository = repository

    @classmethod
    def for_session(cls, sessions_dir: Path, key: str, generation: str, repository: str) -> "SupportCases":
        """工具和可信用户命令使用相同的持久会话身份。"""
        return cls(sessions_dir / "support.sqlite3", json.dumps([key, generation]), repository)

    def _connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.database)
        try:
            db.execute("""CREATE TABLE IF NOT EXISTS support_cases (
                id TEXT PRIMARY KEY, owner TEXT NOT NULL, repository TEXT NOT NULL,
                evidence TEXT NOT NULL
            )""")
            db.execute("""CREATE TABLE IF NOT EXISTS support_drafts (
                case_id TEXT NOT NULL, revision INTEGER NOT NULL, draft TEXT NOT NULL,
                PRIMARY KEY (case_id, revision)
            )""")
            db.execute("""CREATE TABLE IF NOT EXISTS support_reviews (
                case_id TEXT NOT NULL, revision INTEGER NOT NULL, confirmed_at TEXT,
                PRIMARY KEY (case_id, revision)
            )""")
            db.execute("""CREATE TABLE IF NOT EXISTS support_deliveries (
                case_id TEXT PRIMARY KEY, revision INTEGER NOT NULL, issue_number INTEGER
            )""")
        except BaseException:
            db.close()
            raise
        return db

    def collect(
        self, request_id: str, request: RequestEvidence | None, issues: list[IssueEvidence],
        *, case_id: str = "",
    ) -> dict[str, object]:
        """新工单分配标识，补证据时继续使用已有工单。"""
        evidence = _EvidenceSnapshot(request_id=request_id or None, request=request, issue_candidates=issues)
        payload = evidence.model_dump_json()
        with closing(self._connect()) as db, db:
            if case_id:
                updated = db.execute(
                    "UPDATE support_cases SET evidence = ? WHERE id = ? AND owner = ? AND repository = ?",
                    (payload, case_id, self.owner, self.repository),
                )
                if not updated.rowcount:
                    raise SupportError("当前会话找不到这张工单。")
            else:
                case_id = uuid4().hex
                db.execute("INSERT INTO support_cases VALUES (?, ?, ?, ?)",
                           (case_id, self.owner, self.repository, payload))
        return {"case_id": case_id, "repository": self.repository, **evidence.model_dump()}

    def _evidence(self, db: sqlite3.Connection, case_id: str) -> _EvidenceSnapshot:
        row = db.execute(
            "SELECT evidence FROM support_cases WHERE id = ? AND owner = ? AND repository = ?",
            (case_id, self.owner, self.repository),
        ).fetchone()
        if row is None:
            raise SupportError("当前会话找不到这张工单。")
        return _EvidenceSnapshot.model_validate_json(row[0])

    def draft(
        self, case_id: str, decision: Decision, summary: str, *, issue_number: int | None = None,
        issue_draft: dict[str, object] | None = None,
    ) -> dict[str, object]:
        """把证据和本次建议一并冻结，已有 Issue 必须出现在查询结果里。"""
        summary = summary.strip()
        if not summary:
            raise SupportError("请填写研判摘要或需要向客户补问的问题。")
        with closing(self._connect()) as db, db:
            # 锁住场景证据、草稿快照和版本分配，避免并行写入产生冲突版本。
            db.execute("BEGIN IMMEDIATE")
            evidence = self._evidence(db, case_id)
            if db.execute("SELECT 1 FROM support_deliveries WHERE case_id = ?", (case_id,)).fetchone():
                raise SupportError("这张工单已有写回记录，请先查看或核对 Issue 结果。")
            request = evidence.request
            issue = next((item for item in evidence.issue_candidates if item.number == issue_number), None)
            if decision == "link_issue" and issue is None:
                raise SupportError("关联的 Issue 必须来自这张工单的查询结果。")
            if decision != "link_issue" and issue_number is not None:
                raise SupportError("只有关联已有 Issue 时才能填写 Issue 编号。")
            if decision != "draft_issue" and issue_draft is not None:
                raise SupportError("只有起草新的研发 Issue 时才填写 Issue 草稿字段。")
            draft: dict[str, object] = {
                "case_id": case_id, "repository": self.repository, "decision": decision,
                "summary": summary, "request": request.model_dump() if request else None,
                "issue": issue.model_dump() if issue else None,
            }
            if decision == "draft_issue":
                if request is None:
                    raise SupportError("新建 Issue 草稿需要已查到的请求证据。")
                fields = IssueDraftFields.parse(issue_draft)
                draft["issue_draft"] = fields.model_dump()
                draft["issue_preview"] = {"title": fields.title,
                                          "body": f"{fields.body(request)}\n\n{issue_marker(case_id)}"}
            revision = db.execute(
                "SELECT COALESCE(MAX(revision), 0) + 1 FROM support_drafts WHERE case_id = ?", (case_id,),
            ).fetchone()[0]
            draft["revision"] = revision
            db.execute("INSERT INTO support_drafts VALUES (?, ?, ?)",
                       (case_id, revision, json.dumps(draft, ensure_ascii=False)))
        return draft

    @staticmethod
    def _latest_draft(db: sqlite3.Connection, case_id: str) -> sqlite3.Row | None:
        """同时取出最新草稿与该版本的复核记录。"""
        return db.execute("""
            SELECT drafts.revision, drafts.draft, reviews.revision AS reviewed_revision, reviews.confirmed_at
            FROM support_drafts AS drafts
            LEFT JOIN support_reviews AS reviews USING (case_id, revision)
            WHERE drafts.case_id = ? ORDER BY drafts.revision DESC LIMIT 1
        """, (case_id,)).fetchone()

    def _reviewable(self, db: sqlite3.Connection, case_id: str) -> tuple[sqlite3.Row, IssuePreview]:
        self._evidence(db, case_id)
        row = self._latest_draft(db, case_id)
        if row is None:
            raise SupportError("这张工单还没有可预览的研发 Issue 草稿。")
        payload = _StoredIssuePreview.model_validate_json(row["draft"]).issue_preview
        if payload is None:
            raise SupportError("请先生成一份包含完整字段的研发 Issue 草稿。")
        return row, payload

    def preview(self, case_id: str) -> DraftReview:
        """读取当前会话的冻结内容；仅取出内容不会开启确认。"""
        with closing(self._connect()) as db:
            db.row_factory = sqlite3.Row
            row, payload = self._reviewable(db, case_id)
        return DraftReview(case_id=case_id, revision=row["revision"], repository=self.repository,
                           title=payload.title, body=payload.body, confirmed_at=row["confirmed_at"])

    def record_preview(self, preview: DraftReview) -> None:
        """可信展示入口登记本次返回的确切版本，即使此时已有更新的草稿。"""
        with closing(self._connect()) as db, db:
            db.execute("""
                INSERT OR IGNORE INTO support_reviews (case_id, revision)
                SELECT d.case_id, d.revision FROM support_drafts d JOIN support_cases c ON c.id = d.case_id
                WHERE d.case_id = ? AND d.revision = ? AND c.owner = ? AND c.repository = ?
            """, (preview.case_id, preview.revision, self.owner, self.repository))

    def confirm(self, case_id: str, revision: int, *, publish: bool = False) -> IssueDelivery | None:
        """确认并在同一事务内占用写回机会，避免并发确认重复发送。"""
        with closing(self._connect()) as db, db:
            db.row_factory = sqlite3.Row
            db.execute("BEGIN IMMEDIATE")
            row, preview = self._reviewable(db, case_id)
            if row["revision"] != revision:
                raise SupportError("草稿版本已更新，请预览并确认最新版本。")
            if row["reviewed_revision"] is None:
                raise SupportError("请先预览这版草稿，再确认。")
            if publish and issue_marker(case_id) not in preview.body.splitlines():
                raise SupportError("请重新生成并预览这张工单的草稿，再提交到 GitHub。")
            confirmed_at: str | None = row["confirmed_at"]
            if confirmed_at is None:
                confirmed_at = datetime.now(UTC).isoformat()
                db.execute("UPDATE support_reviews SET confirmed_at = ? WHERE case_id = ? AND revision = ?",
                           (confirmed_at, case_id, revision))
            delivery = db.execute("SELECT issue_number FROM support_deliveries WHERE case_id = ?",
                                  (case_id,)).fetchone()
            if delivery is not None:
                number: int | None = delivery["issue_number"]
                state = "published" if number is not None else "reconcile"
                return IssueDelivery(case_id, revision, preview, state, number)
            if publish:
                db.execute("INSERT INTO support_deliveries (case_id, revision) VALUES (?, ?)", (case_id, revision))
                return IssueDelivery(case_id, revision, preview, "send", None)
        return None

    def settle_delivery(self, delivery: IssueDelivery, issue_number: int | None) -> None:
        """保存远端回执，或在明确拒绝后释放该工单的写回机会。"""
        with closing(self._connect()) as db, db:
            if issue_number is None:
                db.execute("DELETE FROM support_deliveries WHERE case_id = ? AND revision = ? AND issue_number IS NULL",
                           (delivery.case_id, delivery.revision))
            else:
                db.execute("UPDATE support_deliveries SET issue_number = ? WHERE case_id = ? AND revision = ? "
                           "AND issue_number IS NULL", (issue_number, delivery.case_id, delivery.revision))

    def status(self, case_id: str) -> dict[str, object]:
        """恢复当前证据与最后一次草稿，即使原对话已压缩。"""
        with closing(self._connect()) as db:
            db.row_factory = sqlite3.Row
            evidence = self._evidence(db, case_id)
            row = self._latest_draft(db, case_id)
            delivery = db.execute("SELECT revision, issue_number FROM support_deliveries WHERE case_id = ?",
                                  (case_id,)).fetchone()
        result: dict[str, object] = {"case_id": case_id, "repository": self.repository,
                                    "evidence": evidence.model_dump(),
                                    "latest_draft": json.loads(row["draft"]) if row else None}
        if row is not None and row["reviewed_revision"] is not None:
            result["review"] = {"revision": row["revision"], "confirmed_at": row["confirmed_at"]}
        if delivery is not None:
            number: int | None = delivery["issue_number"]
            result["delivery"] = {
                "revision": delivery["revision"], "status": "published" if number is not None else "pending",
                "issue_url": f"https://github.com/{self.repository}/issues/{number}" if number is not None else None,
            }
        return result
