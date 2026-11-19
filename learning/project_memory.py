"""M1 项目记忆原型：可信 Host 绑定、可追溯版本与作用域优先的 FTS5 检索。"""

from __future__ import annotations

import json
import re
import sqlite3
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
from uuid import uuid4
from typing import Literal, TypedDict


# 普通报告需要实体或主题线索。英文功能词、缩写片段和通用相对时间词只能辅助匹配。
_WEAK_REPORT_TERMS = frozenset("""
    a an the i me my mine you your yours he him his she her hers it its we us our ours
    they them their theirs this that these those who whom whose what which when where
    why how and or but if as at by for from in of on to with about than into over
    is am are was were be been being do does did have has had can could may might
    must shall should will would not no yes so also there here then just
    s t d m re ve ll don doesn didn isn wasn aren weren won wouldn couldn shouldn
    last next previous ago before after earlier later today yesterday tomorrow now
    day days week weeks weekend weekends month months year years
    monday tuesday wednesday thursday friday saturday sunday
""".split())

# 普通报告补充明确等价词形；活动回顾另扩展具体活动词以找回已批准的参与事实。
_REPORT_TERM_FORMS = {
    "spend": ("spend", "spent"),
    "spent": ("spend", "spent"),
}

# 活动回顾查询关注已发生的参与。活动名词扩展可找回没有复述查询主题的具体活动。
_EVENT_TERMS = frozenset("event events exhibition exhibitions lecture lectures tour tours workshop workshops 活动 展览 讲座 导览".split())
_ATTEND_QUERY = frozenset("attend attended attending participate participated 参加 参与".split())
_PAST_PARTICIPATION = re.compile(
    r"\b(?:i|we)\s+(?:recently\s+)?(?:attended|participated in|went (?:on|to)|volunteered at)\b"
    r"|(?:参加了|参与了|参观了|出席了)"
)


class FactRelation(TypedDict):
    """可信审核确认的单条关系；目标只能是同作用域/事实身份的获准记忆。"""
    kind: Literal["same_value", "later_report", "unresolved"]
    target_id: int


def timestamp(value: str) -> str:
    """统一 UTC 时间排序；拒绝没有时区的观察或生效时间。"""
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError("time must include timezone")
    return parsed.astimezone(timezone.utc).isoformat()


def terms(text: str) -> str:
    """unicode61 不切中文；显式索引单字和相邻双字，支持短词而不引入向量。"""
    words = re.findall(r"[a-z0-9_]+|[\u3400-\u9fff]+", text.lower())
    tokens: list[str] = []
    for word in words:
        if re.fullmatch(r"[\u3400-\u9fff]+", word):
            tokens.extend(word)
            tokens.extend(word[i:i + 2] for i in range(len(word) - 1))
        else:
            tokens.append(word)
    return " ".join(dict.fromkeys(tokens))


@dataclass(frozen=True)
class Candidate:
    """抽取候选不拥有项目身份；fact_key 由 Host 的事实词表约定。"""

    fact_key: str
    kind: str
    text: str
    quote: str
    effective: str
    revision: bool = False
    shared: bool = False


def credential_like(text: str) -> bool:
    """识别候选和自动证据共用的有限凭据模式。"""
    return re.search(r"SYNTHETIC_SECRET|(?:api[_ -]?key|password|密码|密钥)\s*[:=]", text, re.I) is not None


def encode_reference(value: dict | list[dict]) -> str:
    """使用实际送模的 JSON 转义，防止原文伪造上下文标记。"""
    return json.dumps(value, ensure_ascii=False).replace("[", r"\u005b").replace("]", r"\u005d")


def memory_reference(record: dict, *, budget: int = 4000) -> dict | None:
    """可信版本只披露获准字段；普通报告披露完整消息或仅提供来源定位。"""
    if record["report_role"] == "ordinary_report":
        raw = record["raw"]
        if credential_like(raw):
            return None
        locator = {key: record[key] for key in ("source", "session_key", "role", "observed")}
        evidence = locator | {"report_role": "ordinary_report", "user_message": raw}
        # 单条完整消息装不下时保留定位；FTS 短引文不作为替代证据。
        if len(raw) <= budget and len(encode_reference([evidence])) <= budget:
            return evidence
        return locator | {"report_role": "source_locator"}
    return {key: record[key] for key in (
        "id", "project", "fact_key", "kind", "text", "quote", "source",
        "effective", "observed", "status", "role",
        "canonical_value", "relation_kind", "related_memory_id", "report_role",
    )}


class MemoryDB:
    """单用户 Host 所有的持久数据库；调用者不得把模型项目 ID 传给注册/绑定。"""

    def __init__(self, path: Path):
        self.path = path.resolve()
        path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA foreign_keys=ON")
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS projects(id TEXT PRIMARY KEY, root TEXT UNIQUE NOT NULL);
            CREATE TABLE IF NOT EXISTS bindings(session TEXT PRIMARY KEY, project TEXT NOT NULL
                REFERENCES projects(id), cursor INTEGER NOT NULL DEFAULT 0,
                generation TEXT NOT NULL DEFAULT '');
            CREATE TABLE IF NOT EXISTS jobs(session TEXT PRIMARY KEY REFERENCES bindings(session));
            CREATE TABLE IF NOT EXISTS sources(id TEXT PRIMARY KEY, session TEXT NOT NULL
                REFERENCES bindings(session), position INTEGER NOT NULL, role TEXT NOT NULL,
                raw TEXT NOT NULL, observed TEXT NOT NULL, generation TEXT NOT NULL DEFAULT '',
                UNIQUE(session, generation, position));
            CREATE TABLE IF NOT EXISTS memories(id INTEGER PRIMARY KEY, project TEXT NOT NULL,
                fact_key TEXT NOT NULL, kind TEXT NOT NULL, text TEXT NOT NULL, quote TEXT NOT NULL,
                source TEXT NOT NULL REFERENCES sources(id), effective TEXT NOT NULL,
                revision INTEGER NOT NULL, status TEXT NOT NULL DEFAULT 'candidate',
                UNIQUE(source, fact_key));
            CREATE VIRTUAL TABLE IF NOT EXISTS search USING fts5(tokens);
            CREATE TABLE IF NOT EXISTS proposals(id INTEGER PRIMARY KEY,
                source TEXT NOT NULL REFERENCES sources(id), ordinal INTEGER NOT NULL,
                payload TEXT NOT NULL, status TEXT NOT NULL, reason TEXT NOT NULL,
                reviewed_at TEXT, fact_key TEXT, UNIQUE(source,ordinal));
        """)
        # 空字段不推断旧记录的语义；来源、FTS rowid 和既有审核状态保持原身份。
        columns = {r[1] for r in self.db.execute("PRAGMA table_info(memories)")}
        for name, sql_type in (("canonical_value", "TEXT"), ("relation_kind", "TEXT"),
                               ("related_memory_id", "INTEGER"), ("review_basis", "TEXT")):
            if name not in columns:
                self.db.execute(f"ALTER TABLE memories ADD COLUMN {name} {sql_type}")
        self.db.commit()
        self._migrate_generations()
        # 既有失败归属绑定代际的当前游标；空代际的旧待办保留原暂停语义。
        job_columns = {r[1] for r in self.db.execute("PRAGMA table_info(jobs)")}
        with self.db:
            for name, sql_type in (("failures", "INTEGER NOT NULL DEFAULT 0"),
                                   ("retry_at", "REAL"), ("error", "TEXT"), ("category", "TEXT")):
                if name not in job_columns:
                    self.db.execute(f"ALTER TABLE jobs ADD COLUMN {name} {sql_type}")
        if "extraction_mode" not in {r[1] for r in self.db.execute("PRAGMA table_info(bindings)")}:
            with self.db:
                # 空值是旧会话的未知合同；默认空抽取不能接管这类待办。
                self.db.execute("ALTER TABLE bindings ADD COLUMN extraction_mode TEXT NOT NULL DEFAULT ''")

    def extraction_mode(self, session: str, proposed: str) -> str:
        """会话固定抽取模式；旧未知合同仅由显式抽取器认领，不由默认来源模式清空。"""
        self.project(session)
        with self.db:
            self.db.execute("UPDATE bindings SET extraction_mode=? WHERE session=? "
                            "AND extraction_mode='' AND ?!='none'", (proposed, session, proposed))
        return self.db.execute("SELECT extraction_mode FROM bindings WHERE session=?", (session,)).fetchone()[0]

    def set_new_extraction_mode(self, session: str, mode: str) -> None:
        """只在尚无持久历史的新会话上确定来源模式，保留旧未知待办的语义。"""
        with self.db:
            self.db.execute("UPDATE bindings SET extraction_mode=? WHERE session=? "
                            "AND extraction_mode=''", (mode, session))

    def _migrate_generations(self) -> None:
        """保留旧库来源 ID／记忆外键；旧证据归空代际，新 Runtime 使用原生代际。"""
        if "generation" not in {r[1] for r in self.db.execute("PRAGMA table_info(bindings)")}:
            with self.db:
                self.db.execute("ALTER TABLE bindings ADD COLUMN generation TEXT NOT NULL DEFAULT ''")
        if "generation" not in {r[1] for r in self.db.execute("PRAGMA table_info(sources)")}:
            # SQLite 不能原地修改 UNIQUE；仅重建来源表，不改记忆和 FTS 行号。
            self.db.execute("PRAGMA foreign_keys=OFF")
            try:
                with self.db:
                    self.db.execute("BEGIN")
                    self.db.execute("""CREATE TABLE sources_v2(id TEXT PRIMARY KEY,
                        session TEXT NOT NULL REFERENCES bindings(session), position INTEGER NOT NULL,
                        role TEXT NOT NULL, raw TEXT NOT NULL, observed TEXT NOT NULL,
                        generation TEXT NOT NULL DEFAULT '', UNIQUE(session,generation,position))""")
                    self.db.execute("INSERT INTO sources_v2 SELECT *,'' FROM sources")
                    self.db.execute("DROP TABLE sources")
                    self.db.execute("ALTER TABLE sources_v2 RENAME TO sources")
            finally:
                self.db.execute("PRAGMA foreign_keys=ON")

    def sync_cursor(self, session: str, generation: str, messages: list[dict] | None = None) -> int:
        """旧库先核验已消费前缀再衔接；已绑定的原生代际变化才表示重置。"""
        self.project(session)
        with self.db:
            binding = self.db.execute("SELECT generation,cursor FROM bindings WHERE session=?", (session,)).fetchone()
            if not binding[0] and binding[1] and generation:
                old = self.db.execute("SELECT * FROM sources WHERE session=? AND generation='' ORDER BY position",
                                      (session,)).fetchall()
                if messages is None or len(old) != binding[1] or len(messages) < binding[1]:
                    raise ValueError("legacy sync paused: consumed prefix unavailable")
                for index, source in enumerate(old):
                    message = messages[index]
                    when = message.get("timestamp")
                    if (source["position"] != index or source["role"] != message.get("role")
                            or source["raw"] != message.get("content") or not when
                            or timestamp(source["observed"]) != datetime.fromisoformat(when).astimezone(timezone.utc).isoformat()):
                        raise ValueError("legacy sync paused: consumed prefix mismatch")
                # 仅补充代际元数据，保留 s/0 等旧 ID 及所有记忆外键。
                self.db.execute("UPDATE sources SET generation=? WHERE session=? AND generation=''", (generation, session))
                self.db.execute("UPDATE bindings SET generation=? WHERE session=?", (generation, session))
            if binding[0] and binding[0] != generation:
                # 代际切换和退避清理同事务，避免重启后旧错误被当作新代错误。
                self.db.execute("""UPDATE jobs SET failures=0,retry_at=NULL,error=NULL,category=NULL
                    WHERE session=?""", (session,))
            self.db.execute("UPDATE bindings SET generation=?,cursor=0 WHERE session=? AND generation!=?",
                            (generation, session, generation))
        return self.db.execute("SELECT cursor FROM bindings WHERE session=?", (session,)).fetchone()[0]

    def close(self) -> None:
        """提交完成后关闭；SQLite 文件供下一进程重开。"""
        self.db.close()

    def register(self, root: Path) -> str:
        """仅可信 Host 调用；同一规范路径复用身份，身份不来自会话文本。"""
        root = str(root.resolve())
        row = self.db.execute("SELECT id FROM projects WHERE root=?", (root,)).fetchone()
        if row:
            return row[0]
        identity = uuid4().hex
        with self.db:
            self.db.execute("INSERT INTO projects VALUES (?,?)", (identity, root))
        return identity

    def bind(self, session: str, project: str) -> None:
        """会话身份固定；切换项目必须新建会话，不能复用历史。"""
        row = self.db.execute("SELECT project FROM bindings WHERE session=?", (session,)).fetchone()
        if row and row[0] != project:
            raise ValueError("session already bound to another project")
        with self.db:
            self.db.execute("INSERT OR IGNORE INTO bindings(session,project) VALUES (?,?)", (session, project))

    def project(self, session: str) -> str:
        """未知会话拒绝检索，不能降级为全库查询。"""
        row = self.db.execute("SELECT project FROM bindings WHERE session=?", (session,)).fetchone()
        if row is None:
            raise ValueError("unbound session")
        return row[0]

    def enqueue(self, session: str) -> None:
        """回调只登记持久工作；多次通知合并，游标处理真实消息范围。"""
        self.project(session)
        with self.db:
            self.db.execute("INSERT OR IGNORE INTO jobs(session) VALUES (?)", (session,))

    def record(self, session: str, position: int, role: str, raw: str,
               observed: str, candidates: list[Candidate], *, approved: bool = False,
               generation: str = "", proposals: list[dict] | None = None,
               publish_reports: bool = False) -> None:
        """来源、候选、报告和游标同事务；publish_reports 仅用于已校验的结构化提议。"""
        project = self.project(session)
        source = f"{session}/{generation}/{position}" if generation else f"{session}/{position}"
        observed = timestamp(observed)
        with self.db:
            current = self.db.execute("SELECT generation FROM bindings WHERE session=?", (session,)).fetchone()[0]
            if current != generation:
                raise ValueError("sync belongs to a replaced session generation")
            old = self.db.execute("SELECT raw,role FROM sources WHERE id=?", (source,)).fetchone()
            if old and (old[0], old[1]) != (raw, role):
                raise ValueError("source changed: sessions must be append-only")
            self.db.execute("INSERT OR IGNORE INTO sources VALUES (?,?,?,?,?,?,?)",
                            (source, session, position, role, raw, observed, generation))
            for ordinal, proposal in enumerate(proposals or []):
                inserted = self.db.execute("""INSERT OR IGNORE INTO proposals
                    (source,ordinal,payload,status,reason) VALUES (?,?,?,?,?)""",
                    (source, ordinal, json.dumps(proposal["payload"], ensure_ascii=False),
                     proposal["status"], proposal["reason"]))
                if publish_reports and inserted.rowcount and proposal["status"] == "pending":
                    payload = proposal["payload"]
                    if (role == "user" and payload["kind"] == "fact" and not payload["shared"]
                            and payload["text"] == payload["quote"] and payload["effective"] is None
                            and not raw.startswith(("修订决定：", "允许全局共享："))):
                        # 普通更正措辞可以作为原话检索，模型 revision 不参与报告身份或权限。
                        quote = payload["quote"]
                        key = "report:" + sha256(quote.encode()).hexdigest()
                        self._index_memory(project, source, key, "fact", quote, quote, observed,
                                           revision=False, status="reported")
            for c in candidates:
                if role not in {"user", "tool"} or not c.quote or c.quote not in raw:
                    raise ValueError("candidate requires original user/tool evidence")
                if c.kind not in {"fact", "decision", "preference"}:
                    raise ValueError("unsupported memory kind")
                if c.shared and (c.kind != "preference" or role != "user"):
                    raise ValueError("only user-approved preferences may be shared")
                if c.revision and role != "user":
                    raise ValueError("only explicit user revision may supersede")
                if c.revision and not raw.startswith("修订决定："):
                    raise ValueError("revision requires explicit user correction")
                if c.shared and not raw.startswith("允许全局共享："):
                    raise ValueError("sharing requires explicit user permission")
                # revision/shared 是可信审核结果；抽取器只能提出候选，不能自行授权。
                scope = "global" if c.shared else project
                self._index_memory(scope, source, c.fact_key, c.kind, c.text, c.quote,
                                   timestamp(c.effective), revision=c.revision)
                if approved:
                    self._approve(source, c.fact_key)
            advanced = self.db.execute("UPDATE bindings SET cursor=? WHERE session=? AND cursor<?",
                                       (position + 1, session, position + 1))
            # 失败额度属于刚提交的证据；下一位置即使在重启后也从零开始。
            if advanced.rowcount:
                self.db.execute("""UPDATE jobs SET failures=0,retry_at=NULL,error=NULL,category=NULL
                    WHERE session=? AND error IS NOT NULL""", (session,))

    def _index_memory(self, project: str, source: str, key: str, kind: str, text: str,
                      quote: str, effective: str, *, revision: bool,
                      status: str = "candidate") -> None:
        """复用来源/键唯一约束；重复引文不重复写入 FTS。"""
        result = self.db.execute("""INSERT OR IGNORE INTO memories
            (project,fact_key,kind,text,quote,source,effective,revision,status)
            VALUES (?,?,?,?,?,?,?,?,?)""",
            (project, key, kind, text, quote, source, effective, revision, status))
        if result.rowcount:
            self.db.execute("INSERT INTO search(rowid,tokens) VALUES (?,?)",
                            (result.lastrowid, terms(text)))

    def approve(self, source: str, fact_key: str) -> None:
        """可信审核提升候选；当前状态只是投影，历史查询按事件重建。"""
        with self.db:
            self._approve(source, fact_key)

    def _approve(self, source: str, fact_key: str) -> None:
        """在调用者事务中更新投影，保证审核和同步游标一起提交。"""
        row = self.db.execute("SELECT * FROM memories WHERE source=? AND fact_key=? AND status!='reported'",
                              (source, fact_key)).fetchone()
        if row is None:
            raise ValueError("unknown candidate")
        self.db.execute("UPDATE memories SET status='active' WHERE id=?", (row["id"],))
        versions = self._versions(row["project"], row["fact_key"], "9999-12-31T23:59:59+00:00")
        projected = {v["id"]: v["status"] for v in versions}
        for item in self.db.execute("""SELECT id FROM memories WHERE project=? AND fact_key=?
                                    AND status IN ('active','conflict','superseded')""",
                                    (row["project"], row["fact_key"])).fetchall():
            status = projected.get(item[0], "superseded")
            self.db.execute("UPDATE memories SET status=? WHERE id=?", (status, item[0]))

    def _versions(self, project: str, key: str, at: str) -> list[dict]:
        rows = self.db.execute("""SELECT m.*,s.observed,s.raw,s.role FROM memories m
            JOIN sources s ON s.id=m.source WHERE m.project=? AND m.fact_key=?
            AND m.status IN ('active','conflict','superseded') AND m.effective<=? AND s.observed<=?
            ORDER BY m.effective,s.observed,m.id""", (project, key, at, at)).fetchall()
        live: list[dict] = []
        for row in rows:
            if row["revision"]:
                live = []
            live.append(dict(row))
        # 原文不同不等于值冲突；只有可信审核提供的规范值才能合并支持。
        def value(v):
            return ("reviewed", v["canonical_value"]) if v["canonical_value"] is not None else ("raw", v["text"])
        by_id = {v["id"]: v for v in live}
        previous = set()
        for v in live:
            target = by_id.get(v["related_memory_id"])
            if v["relation_kind"] == "later_report" and target is not None:
                previous.update(old["id"] for old in live if value(old) == value(target)
                                and old["effective"] < v["effective"] and old["observed"] < v["observed"])
        current = {value(v) for v in live if v["id"] not in previous}
        conflict = len(current) > 1
        # 旧报告仍可追溯；未被确认关系覆盖的不同值不按入库顺序自动消解。
        return [v | {"status": "conflict" if conflict else "active",
                     "report_role": "previous_report" if v["id"] in previous else
                                    "unresolved" if conflict else "latest_report"}
                for v in live]

    def retrieve(self, session: str, query: str, *, at: str | None = None,
                 limit: int = 5, budget: int = 4000, references: bool = False) -> list[dict]:
        """检索绑定项目在 at 时可见的证据；references=True 只返回预算内的送模字段。"""
        project = self.project(session)
        at = timestamp(at or datetime.now(timezone.utc).isoformat())
        eligible, targets = self._visible_search_targets(project, at)
        query_terms = set(terms(query).split())
        # 候选扩展和参与事实排序使用同一查询判定，避免两阶段口径漂移。
        event_query = bool(query_terms & _ATTEND_QUERY and query_terms & _EVENT_TERMS)
        matched: dict[int, bool] = {}
        for hit, supplemental in self._ranked_matches(query, eligible, targets, event_query=event_query):
            # 同一记录可由正文和旧引文共同命中，保留首次命中的阶段与位置。
            for identity in sorted(targets[hit]):
                matched.setdefault(identity, supplemental)
        def participation(identity: int) -> bool:
            """获准的用户记录须同时提供已参加动作和具体活动线索。"""
            item = eligible[identity]
            evidence = f'{item["text"]} {item["quote"]}'.lower()
            return (event_query and item["role"] == "user"
                    and item["report_role"] != "ordinary_report"
                    and bool(_PAST_PARTICIPATION.search(evidence))
                    and bool(_EVENT_TERMS.intersection(terms(evidence).split())))

        # 在条数与字符预算之前提升参与证据，其余记录保持原有匹配阶段和报告顺序。
        ordered = sorted(matched, key=lambda identity: (
            not participation(identity), matched[identity], eligible[identity]["report_role"] == "previous_report",
        ))
        return self._project_matches(
            (eligible[identity] for identity in ordered),
            limit=limit, budget=budget, references=references,
        )

    def _visible_search_targets(self, project: str, at: str) -> tuple[dict[int, dict], dict[int, list[int]]]:
        """重建时点内的作用域与版本，并建立 FTS 行到可见记录的映射。"""
        keys = self.db.execute("""SELECT DISTINCT project,fact_key FROM memories
            WHERE status!='reported' AND (project=? OR (project='global' AND kind='preference'))""",
            (project,)).fetchall()
        eligible = {v["id"]: v for p, k in keys for v in self._versions(p, k, at)}
        # 已审核的原引文仍可匹配，但只指向该时点有效的可信版本。
        # 有对应审核且均已被正式修订时，旧引文没有可返回的记录。
        reports = self.db.execute("""SELECT m.*,s.observed,s.raw,s.role,s.session AS session_key,
                reviewed.id AS reviewed_id FROM memories m
            JOIN sources s ON s.id=m.source
            JOIN bindings b ON b.session=s.session
            LEFT JOIN memories reviewed ON reviewed.source=m.source AND reviewed.quote=m.quote
                AND reviewed.project=m.project AND reviewed.effective<=?
                AND reviewed.status IN ('active','conflict','superseded')
            WHERE m.project=? AND b.project=m.project AND m.status='reported'
            AND m.effective<=? AND s.observed<=? AND s.role='user'""", (at, project, at, at))
        targets = {identity: [identity] for identity in eligible}
        for row in reports:
            report_id, reviewed_id = row["id"], row["reviewed_id"]
            if reviewed_id is None:
                item = dict(row)
                del item["reviewed_id"]
                eligible[report_id] = item | {"fact_key": None, "report_role": "ordinary_report"}
                targets[report_id] = [report_id]
            elif reviewed_id in eligible:
                targets.setdefault(report_id, []).append(reviewed_id)
        return eligible, targets

    def _ranked_matches(self, query: str, eligible: dict[int, dict],
                        targets: dict[int, list[int]], *, event_query: bool) -> Iterable[tuple[int, bool]]:
        """按匹配阶段和 FTS 排名返回行号；活动扩展与最终排序共用查询判定。"""
        tokens = [t for t in terms(query).split()
                  if not re.fullmatch(r"[\u3400-\u9fff]", t) or len(query.strip()) == 1]
        if not tokens or not targets:
            return
        match = " OR ".join(f'"{t}"' for t in tokens)
        substantive_tokens = [t for t in tokens if t not in _WEAK_REPORT_TERMS]
        substantive = " OR ".join(f'"{t}"' for t in substantive_tokens)
        placeholders = ",".join("?" for _ in targets)
        # 两种命中共用 FTS 分词语义（含下划线短语）。全是弱词时，空短语没有实质命中。
        ranked = self.db.execute(f"""SELECT rowid,
                rowid IN (SELECT rowid FROM search WHERE search MATCH ?) AS substantive_hit
            FROM search WHERE search MATCH ? AND rowid IN ({placeholders}) ORDER BY bm25(search),rowid""",
            (substantive or '""', match, *targets))
        yielded: set[int] = set()
        for identity, substantive_hit in ranked:
            item = eligible.get(identity)
            if not substantive_hit and item is not None and item["report_role"] == "ordinary_report":
                continue
            yielded.add(identity)
            yield identity, False

        # 普通报告补充等价词形；活动回顾额外允许获准记录以具体活动词形入选。
        extra_terms = list(dict.fromkeys(
            form for token in substantive_tokens
            for form in _REPORT_TERM_FORMS.get(token, (token,)) if form != token
        ))
        report_ids = [identity for identity in targets
                      if (item := eligible.get(identity)) is not None
                      and item["report_role"] == "ordinary_report"]
        if event_query:
            extra_terms.extend(sorted(_EVENT_TERMS.difference(tokens)))
            report_ids = list(targets)
        if not extra_terms or not report_ids:
            return
        expanded_tokens = list(dict.fromkeys([*tokens, *extra_terms]))
        expanded_substantive = list(dict.fromkeys([*substantive_tokens, *extra_terms]))
        expanded_match = " OR ".join(f'"{t}"' for t in expanded_tokens)
        expanded_topic = " OR ".join(f'"{t}"' for t in expanded_substantive)
        report_placeholders = ",".join("?" for _ in report_ids)
        # 新词形须同时作为候选词和实质词命中；弱词、日期词仍不能单独入选。
        supplemental = self.db.execute(f"""SELECT rowid FROM search
            WHERE search MATCH ?
            AND rowid IN (SELECT rowid FROM search WHERE search MATCH ?)
            AND rowid IN ({report_placeholders})
            ORDER BY bm25(search),rowid""",
            (expanded_match, expanded_topic, *report_ids))
        for (identity,) in supplemental:
            if identity not in yielded:
                yield identity, True

    @staticmethod
    def _project_matches(items: Iterable[dict], *, limit: int, budget: int, references: bool) -> list[dict]:
        """同源普通报告只投影一次，按实际转义 JSON 长度计预算。"""
        selected: list[dict] = []
        seen_report_sources: set[str] = set()
        used = len(encode_reference([]))
        for item in items:
            is_report = item["report_role"] == "ordinary_report"
            # 同源普通引文投影相同，按来源只生成最靠前的有效引用；可信版本仍按记录 ID 保留。
            if is_report and item["source"] in seen_report_sources:
                continue
            if len(selected) >= limit:
                break
            reference = memory_reference(item, budget=budget)
            if reference is None:
                continue
            if is_report:
                seen_report_sources.add(item["source"])
            size = len(encode_reference(reference)) + (2 if selected else 0)
            if used + size <= budget:
                selected.append(reference if references else item)
                used += size
        return selected
