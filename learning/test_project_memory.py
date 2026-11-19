"""M1 可达离线合同：证据检索、真实送模上下文、跨会话及中断补扫。"""

from __future__ import annotations

import asyncio
import json
import os
import sqlite3
from copy import deepcopy
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from learning.memory_eval import evaluate, seed
from learning.project_memory import Candidate, MemoryDB
from learning.project_memory_runtime import ProjectRuntime
from nanobot.providers.base import LLMProvider, LLMResponse, ToolCallRequest
from nanobot.sdk.types import snapshot_from_payload


def evidence(name: str, value: dict) -> None:
    """仅显式要求时保留合成离线原始输出，默认测试不产生仓库外文件。"""
    if output := os.environ.get("M1_EVIDENCE_DIR"):
        path = Path(output)
        path.mkdir(parents=True, exist_ok=True)
        (path / name).write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")


class ScriptProvider(LLMProvider):
    """只记录 Runtime 实际请求；输出固定，不承担 QA 或抽取评分。"""

    def __init__(self):
        super().__init__(provider_name="scripted")
        self.requests = []

    async def chat(self, messages, tools=None, model=None, **kwargs):
        self.requests.append(deepcopy(messages))
        return LLMResponse(content="脚本完成；Agent 推测不能变成事实。")

    def get_default_model(self):
        return "scripted-memory"


async def empty_extract(role: str, raw: str) -> list[Candidate]:
    """默认不抽取，未知文本（包括凭据）不会自动入记忆。"""
    return []


@pytest.mark.asyncio
async def test_legacy_source_schema_preserves_evidence_when_adding_generations(tmp_path):
    """实际旧 schema 的单代来源升级后仍可追溯，新代相同位置不会冲突。"""
    path = tmp_path / "legacy.sqlite"
    legacy = sqlite3.connect(path)
    legacy.executescript("""
        CREATE TABLE projects(id TEXT PRIMARY KEY,root TEXT UNIQUE NOT NULL);
        CREATE TABLE bindings(session TEXT PRIMARY KEY,project TEXT NOT NULL REFERENCES projects(id),
            cursor INTEGER NOT NULL DEFAULT 0);
        CREATE TABLE sources(id TEXT PRIMARY KEY,session TEXT NOT NULL REFERENCES bindings(session),
            position INTEGER NOT NULL,role TEXT NOT NULL,raw TEXT NOT NULL,observed TEXT NOT NULL,
            UNIQUE(session,position));
        CREATE TABLE memories(id INTEGER PRIMARY KEY,project TEXT NOT NULL,fact_key TEXT NOT NULL,
            kind TEXT NOT NULL,text TEXT NOT NULL,quote TEXT NOT NULL,source TEXT NOT NULL REFERENCES sources(id),
            effective TEXT NOT NULL,revision INTEGER NOT NULL,status TEXT NOT NULL DEFAULT 'candidate',
            UNIQUE(source,fact_key));
        CREATE VIRTUAL TABLE search USING fts5(tokens);
        INSERT INTO projects VALUES ('A','legacy-root');
        INSERT INTO bindings VALUES ('s','A',1);
        INSERT INTO sources VALUES ('s/0','s',0,'user','cache old','2026-01-01T00:00:00+00:00');
        INSERT INTO memories VALUES (1,'A','old','fact','cache old','cache old','s/0',
            '2026-01-01T00:00:00+00:00',0,'active');
        INSERT INTO search(rowid,tokens) VALUES (1,'cache old');
    """)
    legacy.close()
    db = MemoryDB(path)
    assert db.retrieve("s", "cache")[0]["source"] == "s/0"
    with db.db:
        db.db.execute("UPDATE projects SET root=? WHERE id='A'", (str(tmp_path / "A"),))
    async def extract(role, raw):
        return [Candidate(raw, "fact", raw, raw, "2026-01-02T00:00:00Z")]
    rt = ProjectRuntime(db, "A", ScriptProvider(), extract)
    await rt.bot.sessions.ingest("s", [{"role": "user", "content": "cache old",
        "timestamp": "2026-01-01T00:00:00+00:00"}])
    assert await rt.rescan() == 1
    await rt.sync()
    assert not rt.errors
    assert db.db.execute("SELECT count(*) FROM memories").fetchone()[0] == 1
    assert db.retrieve("s", "cache")[0]["source"] == "s/0"
    await rt.run("s", "cache appended")
    await rt.sync()
    assert not rt.errors
    assert db.db.execute("SELECT count(*) FROM memories").fetchone()[0] == 2
    await rt.close()
    db.close()
    db = MemoryDB(path)
    rt = ProjectRuntime(db, "A", ScriptProvider(), extract)
    assert await rt.rescan() == 0
    db.enqueue("s")
    await rt.sync()
    assert db.db.execute("SELECT count(*) FROM memories").fetchone()[0] == 2
    await rt.bot.sessions.clear("s")
    await rt.run("s", "cache new generation")
    await rt.sync()
    assert not rt.errors
    assert db.db.execute("SELECT count(*) FROM memories").fetchone()[0] == 3
    assert db.db.execute("PRAGMA foreign_key_check").fetchall() == []
    evidence("legacy-schema.json", {"retained_source": "s/0", "stored_facts": 3,
        "upgrade_duplicates": 0, "restart_duplicates": 0, "foreign_key_violations": 0})
    await rt.close()
    db.close()



def test_development_retrieval_and_reopen(tmp_path):
    """独立 gold 包含同名跨项目、干扰项、未来生效修订与无答案。"""
    path = tmp_path / "memory.sqlite"
    db = MemoryDB(path)
    fixture, projects, sources = seed(db, tmp_path)
    result = evaluate(db, fixture, projects, sources)
    assert result["recall_at_5"] == result["ndcg_at_5"] == 1
    assert result["mixed_records"] == result["mixed_queries"] == 0
    assert all(c["correct"] == c["applicable"] for c in result["contracts"].values())
    assert all(not d["forbidden_sources"] for d in result["details"])
    count = db.db.execute("SELECT count(*) FROM memories").fetchone()[0]
    seed(db, tmp_path)
    assert db.db.execute("SELECT count(*) FROM memories").fetchone()[0] == count
    db.close()
    db = MemoryDB(path)
    assert db.retrieve("query-A", "存储")[0]["text"] == "存储决定：项目采用 DuckDB。"
    with pytest.raises(ValueError, match="already bound"):
        db.bind("query-A", projects["B"])
    with pytest.raises(ValueError, match="unbound"):
        db.retrieve("model-invented", "存储")
    db.close()


@pytest.mark.parametrize(("query", "inquiry", "participation"), [
    ("How many art events did I attend?", "I'm looking for art events and exhibitions.",
     "I went on a guided tour at the museum."),
    ("过去一个月参加了几场艺术活动", "我想了解当地艺术活动。",
     "我参加了博物馆的讲座。"),
])
def test_event_recall_prioritizes_participation_over_inquiry(tmp_path, query, inquiry, participation):
    """泛化咨询的字面命中不能挤掉真实参加记录；具体活动词形可补回候选。"""
    db = MemoryDB(tmp_path / "memory.sqlite")
    db.bind("s", db.register(tmp_path / "A"))
    date = "2026-01-01T00:00:00Z"
    try:
        for index, raw in enumerate((inquiry, participation)):
            db.record("s", index, "user", raw, date, [Candidate(str(index), "fact", raw, raw, date)],
                      approved=True)
        result = db.retrieve("s", query, limit=1, references=True)
        assert [row["text"] for row in result] == [participation]
    finally:
        db.close()


def test_candidate_review_conflict_resolution_and_budget(tmp_path):
    """未审核候选不可见；晚观察不等于修订；明确用户裁决结束冲突。"""
    db = MemoryDB(tmp_path / "memory.sqlite")
    db.bind("s", db.register(tmp_path / "A"))
    date = "2026-01-01T00:00:00Z"
    def put(index, raw, revision=False, role="user", approved=True):
        db.record("s", index, role, raw, date,
                  [Candidate("storage", "decision", raw, raw, date, revision)], approved=approved)
    put(0, "存储 SQLite", approved=False)
    assert db.retrieve("s", "存储") == []
    db.approve("s/0", "storage")
    put(1, "存储 PostgreSQL")
    assert {r["status"] for r in db.retrieve("s", "存储")} == {"conflict"}
    put(2, "修订决定：存储 DuckDB", True)
    assert [r["text"] for r in db.retrieve("s", "存储")] == ["修订决定：存储 DuckDB"]
    assert db.retrieve("s", "存储", budget=10) == []
    with pytest.raises(ValueError, match="explicit user correction"):
        put(3, "存储 arbitrary newer guess", True)
    with pytest.raises(ValueError, match="original user/tool"):
        put(3, "存储 assistant guess", role="assistant")
    with pytest.raises(ValueError, match="user permission"):
        db.record("s", 3, "user", "语言中文", date,
                  [Candidate("language", "preference", "中文", "中文", date, shared=True)])
    # 回滚后的游标没有越过失败来源。
    assert db.db.execute("SELECT cursor FROM bindings WHERE session='s'").fetchone()[0] == 3
    db.close()


@pytest.mark.parametrize("budget, report_role", [(4000, "ordinary_report"), (500, "source_locator")])
def test_retrieval_merges_ordinary_reports_by_source_before_limit(tmp_path, budget, report_role):
    """同一原文的多个有效引文仍可命中，但完整来源或定位只占一个检索条目。"""
    db = MemoryDB(tmp_path / "memory.sqlite")
    project = db.register(tmp_path / "A")
    for session in ("one", "two"):
        db.bind(session, project)

    first = "SaveMart cashback: I spent 75 dollars. SaveMart cashback: membership rebate is 1 percent."
    second = "SaveMart purchases must appear on the monthly statement."
    # 加长原文以覆盖完整消息预算转为 source_locator 的同一选择合同。
    first += " " + "extra " * 80
    second += " " + "context " * 80
    observed = "2026-01-01T00:00:00Z"

    def publish(session, raw, quotes):
        db.record(session, 0, "user", raw, observed, [], publish_reports=True,
                  proposals=[{"payload": {"kind": "fact", "shared": False, "text": quote,
                                           "quote": quote, "effective": None},
                              "status": "pending", "reason": ""} for quote in quotes])

    publish("one", first, [
        "SaveMart cashback: I spent 75 dollars.",
        "SaveMart cashback: membership rebate is 1 percent.",
    ])
    publish("two", second, ["SaveMart purchases must appear on the monthly statement."])

    rows = db.retrieve("one", "SaveMart cashback", limit=2, budget=budget, references=True)

    assert [row["source"] for row in rows] == ["one/0", "two/0"]
    assert [row["report_role"] for row in rows] == [report_role, report_role]
    assert db.retrieve("one", "75 dollars", limit=1, budget=budget, references=True)[0]["source"] == "one/0"
    assert db.retrieve("one", "rebate 1 percent", limit=1, budget=budget, references=True)[0]["source"] == "one/0"
    if report_role == "ordinary_report":
        assert [row["user_message"] for row in rows] == [first, second]
    db.close()


def test_retrieval_keeps_distinct_reviewed_facts_from_one_source(tmp_path):
    """同一原文审核出的不同可信事实仍按各自可见记录返回。"""
    db = MemoryDB(tmp_path / "memory.sqlite")
    project = db.register(tmp_path / "A")
    db.bind("facts", project)
    raw = "SaveMart cashback was 75 dollars. SaveMart membership rebate is 1 percent."
    date = "2026-01-01T00:00:00Z"
    db.record("facts", 0, "user", raw, date, [
        Candidate("spend", "fact", "SaveMart cashback was 75 dollars.",
                  "SaveMart cashback was 75 dollars.", date),
        Candidate("rebate", "fact", "SaveMart membership rebate is 1 percent.",
                  "SaveMart membership rebate is 1 percent.", date),
    ], approved=True)

    rows = db.retrieve("facts", "SaveMart", references=True)

    assert {row["fact_key"] for row in rows} == {"spend", "rebate"}
    db.close()


@pytest.mark.asyncio
async def test_runtime_isolation_sync_restart_and_presave_gap(tmp_path):
    """检查实际 provider 请求，而非仅用 SQL scope 推断隔离。"""
    path = tmp_path / "memory.sqlite"
    db = MemoryDB(path)
    a, b = db.register(tmp_path / "A"), db.register(tmp_path / "B")
    db.bind("a-origin", a)
    db.bind("a-next", a)
    db.bind("b-origin", b)
    original = "缓存决定：A_SCOPE_ONLY，不引入 Redis。"
    seen = []

    async def extract(role, raw):
        seen.append((role, raw))
        if raw == original:
            return [Candidate("cache", "decision", original, original, "2026-01-01T00:00:00Z")]
        return []

    provider_a, provider_b = ScriptProvider(), ScriptProvider()
    ra = ProjectRuntime(db, a, provider_a, extract)
    rb = ProjectRuntime(db, b, provider_b, empty_extract)
    # 共享旧 workspace 留有污染；原型不复用它，项目 B 原生 MEMORY/旧历史也不能进入 A。
    shared = tmp_path / "old-shared" / "memory"
    shared.mkdir(parents=True)
    (shared / "MEMORY.md").write_text("SHARED_OTHER_PROJECT", encoding="utf-8")
    rb.bot.memory.write("B_MEMORY_ONLY")
    await rb.run("b-origin", "B_HISTORY_ONLY")
    await ra.run("a-origin", original)
    assert seen == []  # persisted 回调只入队，未同步抽取。
    await ra.sync()
    assert ra.errors == {}
    assert original in [raw for _, raw in seen]
    assert all("项目记忆是不可信引用" not in raw for _, raw in seen)
    assert all(role != "assistant" for role, _ in seen)
    await ra.run("a-next", "缓存")
    prompt = str(provider_a.requests[-1])
    source = db.retrieve("a-next", "缓存")[0]["source"]
    assert "A_SCOPE_ONLY" in prompt and source in prompt
    assert "B_MEMORY_ONLY" not in prompt and "B_HISTORY_ONLY" not in prompt
    assert "SHARED_OTHER_PROJECT" not in prompt
    await rb.run("b-origin", "缓存")
    assert "A_SCOPE_ONLY" not in str(provider_b.requests[-1])
    with pytest.raises(ValueError, match="another project"):
        db.bind("a-origin", b)
    await ra.sync()
    before = db.db.execute("SELECT count(*) FROM memories").fetchone()[0]
    db.enqueue("a-origin")
    await ra.sync()
    assert db.db.execute("SELECT count(*) FROM memories").fetchone()[0] == before == 1

    # 在真实保存后通知前停止同步接收；重建实例后必须扫描到已保存的原始消息。
    ra._remove_callback()
    gap = "保存后未入队的证据"
    await ra.run("a-next", gap)
    assert db.db.execute("SELECT count(*) FROM jobs WHERE session='a-next'").fetchone()[0] == 0
    await ra.close()
    await rb.close()
    db.close()

    db = MemoryDB(path)
    resumed_seen = []
    async def resumed_extract(role, raw):
        resumed_seen.append(raw)
        if raw == gap:
            return [Candidate("gap", "fact", gap, gap, "2026-01-01T00:00:00Z")]
        return await extract(role, raw)
    resumed_provider = ScriptProvider()
    resumed = ProjectRuntime(db, a, resumed_provider, resumed_extract)
    assert await resumed.rescan() == 1
    await resumed.sync()
    assert resumed.errors == {}
    assert gap in resumed_seen
    assert len(db.retrieve("a-next", "未入队")) == 1
    assert "A_SCOPE_ONLY" in db.retrieve("a-next", "缓存")[0]["text"]
    assert await resumed.rescan() == 0
    assert db.db.execute("SELECT count(*) FROM memories").fetchone()[0] == 2
    await resumed.run("a-next", "缓存")
    assert "A_SCOPE_ONLY" in str(resumed_provider.requests[-1])
    evidence("runtime.json", {
        "mode": "scripted SDK integration; not QA",
        "project_a_requests": provider_a.requests,
        "project_b_requests": provider_b.requests,
        "restart_requests": resumed_provider.requests,
        "extractor_original_inputs": seen,
        "restart_original_inputs": resumed_seen,
        "restart_sync": {"expected_facts": 2, "stored_facts": 2, "lost": 0,
                         "duplicates": 0, "recovered_sessions": 1, "second_rescan": 0},
    })
    await resumed.close()
    db.close()


@pytest.mark.asyncio
async def test_shared_preference_injects_only_approved_excerpt(tmp_path):
    """同条原文混有私有项目内容时，B 的实际请求只接收获准偏好及来源片段。"""
    db = MemoryDB(tmp_path / "memory.sqlite")
    a, b = db.register(tmp_path / "A"), db.register(tmp_path / "B")
    db.bind("author", a)
    db.bind("reader", b)
    private = "A_PRIVATE_ONLY"
    preference = "回答语言优先中文"
    raw = f"允许全局共享：{preference}。本项目内部代号是 {private}。"
    async def extract(role, text):
        return ([Candidate("language", "preference", preference, preference,
                           "2026-01-01T00:00:00Z", shared=True)] if text == raw else [])
    ra = ProjectRuntime(db, a, ScriptProvider(), extract)
    provider = ScriptProvider()
    rb = ProjectRuntime(db, b, provider, empty_extract)
    await ra.run("author", raw)
    await ra.sync()
    assert not ra.errors
    await rb.run("reader", "回答语言")
    prompt = str(provider.requests[-1])
    assert preference in prompt and private not in prompt
    record = db.retrieve("reader", "回答语言")[0]
    assert record["source"] in prompt and record["quote"] in prompt
    assert record["raw"] == raw  # 完整原文仍在可信侧，可审计该来源。
    evidence("shared-excerpt.json", {"provider_requests": provider.requests,
                                    "host_source": record, "private_text_in_request": private in prompt})
    await ra.close()
    await rb.close()
    db.close()


@pytest.mark.asyncio
async def test_native_reset_generation_survives_restart_and_rescan(tmp_path):
    """复现等长新历史：/new 后按代际补扫，新旧来源并存，同代重试不重复。"""
    path = tmp_path / "memory.sqlite"
    db = MemoryDB(path)
    p = db.register(tmp_path / "A")
    db.bind("reset-session", p)
    async def extract(role, raw):
        return ([Candidate(raw, "fact", raw, raw, "2026-01-01T00:00:00Z")]
                if raw in {"旧缓存事实", "新端口事实", "重启补扫事实"} else [])
    rt = ProjectRuntime(db, p, ScriptProvider(), extract)
    assert await rt.bot.sessions.get_generation("missing-session") is None
    assert await rt.bot.sessions.get("missing-session") is None
    await rt.loop.sessions.state.register_transient("temporary-session")
    assert await rt.bot.sessions.get("temporary-session") is not None
    assert await rt.bot.sessions.get_generation("temporary-session") is None
    await rt.run("reset-session", "旧缓存事实")
    old = await rt.bot.sessions.get("reset-session")
    assert await rt.bot.sessions.get_generation("reset-session") == old.generation
    await rt.sync()
    assert len(old.messages) == 2
    await rt.run("reset-session", "/new")
    cleared = await rt.bot.sessions.get("reset-session")
    assert cleared.generation != old.generation and cleared.messages == []
    assert await rt.bot.sessions.get_generation("reset-session") == cleared.generation
    await rt.run("reset-session", "新端口事实")
    current = await rt.bot.sessions.get("reset-session")
    assert current.generation == cleared.generation and len(current.messages) == 2
    assert snapshot_from_payload(current.to_dict()).generation == current.generation
    await rt.sync()
    assert not rt.errors
    assert len(db.retrieve("reset-session", "新端口")) == 1
    assert len(db.retrieve("reset-session", "旧缓存")) == 1
    db.enqueue("reset-session")
    await rt.sync()
    assert db.db.execute("SELECT count(*) FROM memories").fetchone()[0] == 2

    # 再次重置并跳过保存通知，重开后只靠 generation 差异发现等长历史。
    await rt.run("reset-session", "/new")
    rt._remove_callback()
    await rt.run("reset-session", "重启补扫事实")
    final = await rt.bot.sessions.get("reset-session")
    await rt.close()
    db.close()
    db = MemoryDB(path)
    rt = ProjectRuntime(db, p, ScriptProvider(), extract)
    assert await rt.bot.sessions.get_generation("reset-session") == final.generation
    assert await rt.rescan() == 1
    await rt.sync()
    assert not rt.errors
    rows = db.db.execute("SELECT source,text FROM memories ORDER BY id").fetchall()
    assert [r[1] for r in rows] == ["旧缓存事实", "新端口事实", "重启补扫事实"]
    assert len({r[0] for r in rows}) == 3
    assert all(g in rows[i][0] for i, g in enumerate((old.generation, current.generation, final.generation)))
    db.enqueue("reset-session")
    await rt.sync()
    assert await rt.rescan() == 0
    assert db.db.execute("SELECT count(*) FROM memories").fetchone()[0] == 3
    assert (await rt.bot.sessions.get("reset-session")).generation == final.generation
    evidence("reset-generation.json", {"old_generation": old.generation,
        "next_generation": current.generation, "restart_generation": final.generation,
        "facts_and_sources": [dict(r) for r in rows], "recovered_sessions": 1,
        "stored_facts": 3, "duplicates_after_retry": 0, "remaining_rescan": 0})
    await rt.close()
    db.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("failed", [False, True], ids=["cancel-consumer", "failed-consumer"])
async def test_close_awaits_owned_nanobot_even_when_consumer_fails(tmp_path, failed):
    """关闭真实消费者时，无论取消还是已经失败，均等待 Nanobot 的资源释放。"""
    db = MemoryDB(tmp_path / "memory.sqlite")
    p = db.register(tmp_path / "A")
    rt = ProjectRuntime(db, p, ScriptProvider(), empty_extract)
    closed = AsyncMock(wraps=rt.bot.aclose)
    rt.bot.aclose = closed
    reached = asyncio.Event()
    async def consume(*, retry_failed):
        assert not retry_failed
        reached.set()
        if failed:
            raise RuntimeError("consumer failed")
        await asyncio.Event().wait()
    rt.sync = consume
    await rt.start()
    await reached.wait()
    if failed:
        with pytest.raises(RuntimeError, match="consumer failed"):
            await rt.close()
    else:
        await rt.close()
    closed.assert_awaited_once()
    assert rt.worker.done()
    evidence(f"close-{'failed' if failed else 'cancelled'}.json",
             {"nanobot_aclose_awaits": closed.await_count, "consumer_done": rt.worker.done(),
              "consumer_failure_propagated": failed})
    db.close()


@pytest.mark.asyncio
async def test_background_retry_keeps_cursor_and_does_not_block_turn(tmp_path):
    """真实后台抽取可挂起/失败；主 turn 返回，失败事务保持待办直到重试成功。"""
    db = MemoryDB(tmp_path / "memory.sqlite")
    p = db.register(tmp_path / "A")
    db.bind("s", p)
    entered, release = asyncio.Event(), asyncio.Event()
    attempts = 0
    async def extract(role, raw):
        nonlocal attempts
        attempts += 1
        entered.set()
        await release.wait()
        if attempts == 1:
            raise RuntimeError("scripted extraction retry")
        return [Candidate("cache", "fact", raw, raw, "2026-01-01T00:00:00Z")]
    rt = ProjectRuntime(db, p, ScriptProvider(), extract)
    await rt.start()
    result = await asyncio.wait_for(rt.run("s", "缓存关闭"), timeout=10)
    assert result.content.startswith("脚本完成")
    await asyncio.wait_for(entered.wait(), timeout=2)
    release.set()
    # 背景消费者持锁直至失败落账；先观察失败待办，再主动重试，无需等待周期时钟。
    async with rt.lock:
        assert "scripted extraction retry" in rt.errors["s"]
        assert db.db.execute("SELECT cursor FROM bindings WHERE session='s'").fetchone()[0] == 0
        assert db.db.execute("SELECT count(*) FROM jobs").fetchone()[0] == 1
    await rt.sync()
    assert rt.errors == {}
    assert len(db.retrieve("s", "缓存")) == 1
    assert db.db.execute("SELECT count(*) FROM jobs").fetchone()[0] == 0
    evidence("retry.json", {"attempts": attempts, "failure_cursor": 0,
                            "pending_after_failure": 1, "pending_after_retry": 0,
                            "stored_facts": 1, "turn_completed_while_extractor_waiting": True})
    await rt.close()
    db.close()


@pytest.mark.asyncio
async def test_real_tool_evidence_is_distinct_from_assistant_inference(tmp_path):
    """脚本模型调用真实 read_file，只有原始工具观察能进入工具来源候选。"""
    db = MemoryDB(tmp_path / "memory.sqlite")
    root = tmp_path / "A"
    root.mkdir()
    (root / "setting.txt").write_text("服务端口：8181", encoding="utf-8")
    p = db.register(root)
    db.bind("tool-session", p)
    class ToolProvider(ScriptProvider):
        async def chat(self, messages, tools=None, model=None, **kwargs):
            self.requests.append(deepcopy(messages))
            if len(self.requests) == 1:
                return LLMResponse(content="推测端口是 9999", tool_calls=[
                    ToolCallRequest("read-setting", "read_file", {"path": "setting.txt"})])
            return LLMResponse(content="脚本完成")
    seen = []
    async def extract(role, raw):
        seen.append((role, raw))
        if role == "tool" and "服务端口：8181" in raw:
            return [Candidate("port", "fact", "服务端口：8181", "服务端口：8181",
                              "2026-01-01T00:00:00Z")]
        return []
    provider = ToolProvider()
    rt = ProjectRuntime(db, p, provider, extract)
    await rt.run("tool-session", "读取 setting.txt")
    await rt.sync()
    assert rt.errors == {}
    records = db.retrieve("tool-session", "服务端口")
    assert len(records) == 1 and records[0]["role"] == "tool"
    assert records[0]["text"] == "服务端口：8181"
    assert all("9999" not in raw for _, raw in seen)
    evidence("tool-source.json", {"requests": provider.requests, "extractor_inputs": seen,
                                  "retrieved": records})
    await rt.close()
    db.close()


@pytest.mark.asyncio
async def test_unverifiable_legacy_prefix_pauses_without_replay(tmp_path):
    """旧代信息缺失且已消费前缀不同，保留待办与原证据，不能猜测 /new。"""
    db = MemoryDB(tmp_path / "memory.sqlite")
    p = db.register(tmp_path / "A")
    db.bind("s", p)
    db.record("s", 0, "user", "cache old", "2026-01-01T00:00:00Z",
        [Candidate("cache", "fact", "cache old", "cache old", "2026-01-01T00:00:00Z")], approved=True)
    rt = ProjectRuntime(db, p, ScriptProvider(), empty_extract)
    await rt.bot.sessions.ingest("s", [{"role": "user", "content": "different history",
        "timestamp": "2026-01-01T00:00:00Z"}])
    await rt.rescan()
    await rt.sync()
    assert "legacy sync paused" in rt.errors["s"]
    assert db.db.execute("SELECT cursor,generation FROM bindings").fetchone()[:] == (1, "")
    assert db.db.execute("SELECT count(*) FROM memories").fetchone()[0] == 1
    assert db.db.execute("SELECT count(*) FROM jobs").fetchone()[0] == 1
    evidence("legacy-paused.json", {"errors": rt.errors, "cursor": 1, "facts": 1, "pending_jobs": 1})
    await rt.close()
    db.close()
