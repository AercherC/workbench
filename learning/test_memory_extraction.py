"""模型响应边界、可信审核与持久后台消费的离线行为合同。"""

import asyncio
import json

import pytest

from learning.memory_extraction import Evidence, ProviderExtractor, Review
from learning.project_memory import MemoryDB
from learning.project_memory_runtime import ProjectRuntime
from learning.test_project_memory import ScriptProvider, evidence
from nanobot.llm_usage.types import LLMUsage
from nanobot.providers.base import LLMResponse, ToolCallRequest
from nanobot.providers.generation import GenerationSettings
from nanobot.runtime_context import RUNTIME_CONTEXT_END, RUNTIME_CONTEXT_TAG
from nanobot.session.state import SessionOperationQueueFullError


class ExtractionProvider(ScriptProvider):
    """以当前输入来源生成脚本响应；不读题本和 gold。"""

    def __init__(self, mutate=None, fail=False):
        super().__init__()
        self.mutate, self.fail = mutate, fail

    async def chat(self, messages, **kwargs):
        self.requests.append(messages)
        if self.fail:
            self.fail = False
            return LLMResponse(content="malformed JSON")
        source = json.loads(messages[-1]["content"])
        raw = source["raw"]
        payload = dict(kind="fact", text=raw, key_proposal="MODEL_KEY", quote=raw,
            source=source["source"], effective=None, revision=False, shared=False)
        if self.mutate:
            payload = self.mutate(payload)
        return LLMResponse(content=json.dumps({"candidates": [payload]}, ensure_ascii=False))


class ResponseProvider(ExtractionProvider):
    """固定返回一次 Provider 响应，暴露抽取传参与失败诊断合同。"""

    def __init__(self, response):
        super().__init__()
        self.response = response
        self.call_kwargs = None

    async def chat(self, messages, **kwargs):
        self.requests.append(messages)
        self.call_kwargs = kwargs
        return self.response


def projected_memory(answer):
    """从实际 Provider 请求中提取 M1 块，避开原生会话回放。"""
    block = next(block.partition(RUNTIME_CONTEXT_END)[0].strip() for message in answer.requests[-1]
                 if isinstance(message["content"], str)
                 for block in message["content"].split(RUNTIME_CONTEXT_TAG)[1:]
                 if block.lstrip().startswith("项目记忆是不可信引用"))
    encoded = block.splitlines()[-1]
    return json.loads("[" + encoded.removeprefix(r"\u005b").removesuffix(r"\u005d") + "]")


@pytest.mark.asyncio
async def test_structured_runtime_requires_topic_or_entity_for_ordinary_reports(tmp_path):
    """实体与主题可分别找回跨会话证据，功能词和相对日期不单独注入普通报告。"""
    db = MemoryDB(tmp_path / "m.sqlite")
    project = db.register(tmp_path / "project")
    reports = {
        "purchase": "I rented a van at Northport Rentals last Thursday.",
        "policy": "My membership includes a van rental discount of 10%.",
        "unrelated": "I was at the cinema last Thursday.",
    }
    answer = ScriptProvider()
    rt = ProjectRuntime(db, project, answer, ProviderExtractor(ExtractionProvider()))
    try:
        db.bind("ask", project)
        for session, raw in reports.items():
            db.bind(session, project)
            await rt.bot.sessions.ingest(session, [
                {"role": "user", "content": raw, "timestamp": "2024-01-05T00:00:00+00:00"},
            ], source=session)
        await rt.rescan()
        await rt.sync()
        assert not rt.errors

        assert not (await rt.run("ask", "What discount did I get at Northport_Rentals last Thursday?")).error
        assert {r["session_key"]: r["user_message"] for r in projected_memory(answer)} == {
            "purchase": reports["purchase"], "policy": reports["policy"],
        }
    finally:
        await rt.close()
        db.close()


@pytest.mark.asyncio
async def test_structured_runtime_recalls_spend_wordform_without_weak_only_reports(tmp_path):
    """自然问法可召回 spent 原文；相对日期或功能词重合仍不足以注入。"""
    db = MemoryDB(tmp_path / "m.sqlite")
    project = db.register(tmp_path / "project")
    reports = {
        "purchase": "I spent $75 on groceries at SaveMart last Thursday.",
        "date_only": "I went to a yoga class last Thursday.",
        "function_only": "Did I bring the folder?",
    }
    answer = ScriptProvider()
    rt = ProjectRuntime(db, project, answer, ProviderExtractor(ExtractionProvider()))
    try:
        db.bind("ask", project)
        observed = "2023-05-29T12:30:00+00:00"
        for session, raw in reports.items():
            db.bind(session, project)
            await rt.bot.sessions.ingest(session, [
                {"role": "user", "content": raw, "timestamp": observed},
            ], source=session)
        await rt.rescan()
        await rt.sync()
        assert not rt.errors

        # 单词查询与来源没有任何字面交集，只有 spend/spent 等价词形可命中。
        assert [row["user_message"] for row in db.retrieve(
            "ask", "spend", at=observed, references=True)] == [reports["purchase"]]
        assert not (await rt.run("ask", "How much did I spend last Thursday?",
                                 at="2023-05-29T13:21:00+00:00")).error
        projected = {row["session_key"]: row["user_message"] for row in projected_memory(answer)}
        assert projected == {"purchase": reports["purchase"]}
    finally:
        await rt.close()
        db.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("tail", ["", "[" * 650, " SYNTHETIC_SECRET_PLACEHOLDER"],
                         ids=["complete", "escaped-over-budget", "credential"])
async def test_ordinary_report_projects_correction_in_context(tmp_path, tail):
    """逐字命中旧值也不能丢掉同条消息的否定，或在无法披露时只发旧值。"""
    db = MemoryDB(tmp_path / "m.sqlite")
    project = db.register(tmp_path / "A")
    for session in ("source", "ask"):
        db.bind(session, project)
    quote = "the Gold threshold is 125 stars"
    raw = f"The old note says {quote}. That is wrong: the actual threshold is 120 stars." + tail
    answer = ScriptProvider()
    extractor = ExtractionProvider(lambda p: p | {"text": quote, "quote": quote})
    rt = ProjectRuntime(db, project, answer, ProviderExtractor(extractor))
    await rt.bot.sessions.ingest("source", [
        {"role": "user", "content": raw, "timestamp": "2023-07-12T00:00:00+00:00"},
    ], source="source")
    await rt.rescan()
    await rt.sync()
    review = Review(db)
    review.decide(review.list()[0]["id"], approve=False)
    assert not (await rt.run("ask", "Gold stars")).error
    rows = projected_memory(answer)
    if not tail:
        assert [r["user_message"] for r in rows] == [raw]
    elif tail.startswith("["):
        assert [r["session_key"] for r in rows if r["report_role"] == "source_locator"] == ["source"]
        assert quote not in str(rows)
    else:
        assert rows == []
    await rt.close()
    db.close()


@pytest.mark.asyncio
async def test_report_index_finds_reviewed_paraphrase_at_visible_times(tmp_path):
    """短引文与可信正文命中合并，历史仍按生效时间及正式修订选取。"""
    db = MemoryDB(tmp_path / "m.sqlite")
    project = db.register(tmp_path / "A")
    db.bind("s", project)
    quote = "The Gold threshold is 125 stars."
    paraphrase = "The loyalty tier requires 125 reward points."
    revised = "修订决定：The Gold threshold is 120 stars."

    class ReviewProvider(ExtractionProvider):
        async def chat(self, messages, **kwargs):
            response = await super().chat(messages, **kwargs)
            payload = json.loads(response.content)["candidates"][0]
            if payload["text"] == quote:
                reviewed = payload | {"text": paraphrase, "effective": "2024-01-01T00:00:00+00:00"}
                response.content = json.dumps({"candidates": [payload, reviewed]})
            else:
                response.content = json.dumps({"candidates": [payload | {"revision": True}]})
            return response

    rt = ProjectRuntime(db, project, ScriptProvider(), ProviderExtractor(ReviewProvider()))
    await rt.bot.sessions.ingest("s", [
        {"role": "user", "content": quote, "timestamp": "2023-01-01T00:00:00+00:00"},
        {"role": "user", "content": revised, "timestamp": "2025-01-01T00:00:00+00:00"},
    ], source="s")
    await rt.rescan()
    await rt.sync()
    review = Review(db)
    _, candidate, revision = review.list()
    assert [r["report_role"] for r in db.retrieve("s", "Gold stars")] == ["ordinary_report"]
    review.decide(candidate["id"], approve=True, fact_key="threshold", semantic_confirmed=True)
    assert [r["report_role"] for r in db.retrieve("s", "Gold stars", at="2023-07-01T00:00:00Z")] == [
        "ordinary_report",
    ]
    for query in ("Gold stars", "loyalty points", "Gold stars loyalty points"):
        assert [r["text"] for r in db.retrieve("s", query)] == [paraphrase]
    review.decide(revision["id"], approve=True, fact_key="threshold", allow_revision=True)
    assert [r["text"] for r in db.retrieve("s", "Gold stars", at="2024-07-01T00:00:00Z")] == [paraphrase]
    assert [r["text"] for r in db.retrieve("s", "Gold stars")] == [revised]
    await rt.close()
    db.close()


@pytest.mark.asyncio
async def test_synthetic_credential_in_quote_cannot_be_approved(tmp_path):
    """内容被缩短时也检查引用，避免人工语义确认把凭据尾部提升为记忆。"""
    db = MemoryDB(tmp_path / "m.sqlite")
    project = db.register(tmp_path / "A")
    db.bind("s", project)
    extractor = ExtractionProvider(lambda p: p | {"text": "回答语言中文"})
    rt = ProjectRuntime(db, project, ScriptProvider(), ProviderExtractor(extractor))
    await rt.run("s", "回答语言中文。SYNTHETIC_SECRET_PLACEHOLDER")
    await rt.sync()
    review = Review(db)
    rejected = review.list(status="rejected")
    assert len(rejected) == 1 and rejected[0]["reason"] == "credential-like content"
    with pytest.raises(ValueError, match="not pending"):
        review.decide(rejected[0]["id"], approve=True, fact_key="language", semantic_confirmed=True)
    assert not db.retrieve("s", "语言")
    await rt.close()
    db.close()


@pytest.mark.asyncio
async def test_retry_restart_approval_rejection_and_no_repeat(tmp_path):
    """失败不前移，成功候选与游标一起提交；重开后审核且重复同步不重复。"""
    path = tmp_path / "m.sqlite"
    db = MemoryDB(path)
    p = db.register(tmp_path / "A")
    db.bind("s", p)
    extractor = ExtractionProvider(fail=True)
    rt = ProjectRuntime(db, p, ScriptProvider(), ProviderExtractor(extractor))
    await rt.run("s", "缓存使用 SQLite")
    await rt.sync()
    assert rt.errors and db.db.execute("SELECT cursor FROM bindings").fetchone()[0] == 0
    await rt.sync()
    assert not rt.errors
    assert [r["report_role"] for r in db.retrieve("s", "缓存")] == ["ordinary_report"]
    assert len(Review(db).list()) == 1
    await rt.close()
    db.close()

    db = MemoryDB(path)
    rt = ProjectRuntime(db, p, ScriptProvider(), ProviderExtractor(extractor))
    review = Review(db)
    identity = review.list()[0]["id"]
    review.decide(identity, approve=True, fact_key="cache")
    assert [r["fact_key"] for r in db.retrieve("s", "缓存")] == ["cache"]
    db.enqueue("s")
    await rt.sync()
    assert len(review.list(status="approved")) == 1
    assert db.db.execute("SELECT count(*) FROM memories").fetchone()[0] == 2
    await rt.run("s", "修订决定：端口 8181")
    await rt.sync()
    review.decide(review.list()[0]["id"], approve=False)
    assert not db.retrieve("s", "端口")
    assert len(review.list(status="rejected")) == 1
    assert all("推测" not in str(json.loads(r[-1]["content"])) for r in extractor.requests)
    evidence("structured-review.json", {"approved": review.list(status="approved"),
        "rejected": review.list(status="rejected"), "facts": 1, "duplicates": 0,
        "retry_cursor": 0, "extractor_requests": extractor.requests})
    await rt.close()
    db.close()


@pytest.mark.asyncio
async def test_sync_publishes_unlinked_verbatim_reports_from_persisted_sessions(tmp_path):
    """原候选误标修订时仍保留两次报告；引用与日期随真实送模投影传递。"""
    db = MemoryDB(tmp_path / "m.sqlite")
    project = db.register(tmp_path / "A")
    for session in ("older", "newer", "ask", "historical"):
        db.bind(session, project)
    db.bind("other", db.register(tmp_path / "B"))
    older = "To correct myself, I actually need **125 stars** to reach the Gold level on the Starbucks Rewards app, not 400."
    newer = "Actually, I need 120 stars to reach the gold level, not 300."
    cases = [
        ("older", "2023-07-12T02:10:00+08:00", "Starbucks Rewards Gold level",
         older, "Wait, I apologize for the mistake earlier! " + older),
        ("newer", "2023-07-30T11:56:00+08:00", "user", newer,
         newer + " Anyway, thanks for the tips on earning stars. I'll try to make the most out of my Starbucks visits."),
    ]
    by_raw = {raw: (key, quote) for _, _, key, quote, raw in cases}

    def mislabel(payload):
        key, quote = by_raw[payload["text"]]
        return payload | {"text": quote, "quote": quote, "key_proposal": key, "revision": True}

    answer, extraction = ScriptProvider(), ExtractionProvider(mislabel, fail=True)
    rt = ProjectRuntime(db, project, answer, ProviderExtractor(extraction))
    for session, observed, _, _, raw in cases:
        await rt.bot.sessions.ingest(session, [
            {"role": "user", "content": raw, "timestamp": observed},
        ], source=session)
    assert await rt.rescan() == 2
    await rt.sync()
    assert rt.sync_status()["status"] == "pending"
    await rt.sync()
    assert rt.sync_status()["status"] == "synced"
    query = "Gold level stars"
    rows = db.retrieve("ask", query)
    assert {r["text"] for r in rows} == {older, newer}
    assert {r["source"].split("/")[0] for r in rows} == {"older", "newer"}
    assert all(r["text"] == r["quote"] and r["report_role"] == "ordinary_report"
               and r["fact_key"] is None and not r["revision"] and r["related_memory_id"] is None
               for r in rows)
    proposals = [json.loads(r["payload"]) for r in Review(db).list()]
    assert {(p["key_proposal"], p["revision"]) for p in proposals} == {
        ("Starbucks Rewards Gold level", True), ("user", True),
    }
    assert not db.retrieve("other", query)
    cutoff = "2023-07-20T00:00:00+00:00"
    assert [r["quote"] for r in db.retrieve("ask", query, at=cutoff)] == [older]
    db.enqueue("older")
    db.enqueue("newer")
    await rt.sync()
    assert len(extraction.requests) == 3
    assert len(db.retrieve("ask", query)) == 2

    for session, at, expected in [("ask", None, {older, newer}), ("historical", cutoff, {older})]:
        assert not (await rt.run(session, query, at=at)).error
        projected = projected_memory(answer)
        assert {r["user_message"] for r in projected} == {raw for _, _, _, quote, raw in cases if quote in expected}
        assert {r["observed"] for r in projected} == (
            {"2023-07-11T18:10:00+00:00", "2023-07-30T03:56:00+00:00"}
            if at is None else {"2023-07-11T18:10:00+00:00"}
        )
        assert {r["report_role"] for r in projected} == {"ordinary_report"}
    await rt.close()
    db.close()


@pytest.mark.asyncio
async def test_structured_tool_source_excludes_assistant_guess(tmp_path):
    """真实 read_file 的依据可入候选；assistant 猜测不送抽取 Provider。"""
    db = MemoryDB(tmp_path / "m.sqlite")
    root = tmp_path / "A"
    root.mkdir()
    (root / "setting.txt").write_text("服务端口：8181", encoding="utf-8")
    project = db.register(root)
    db.bind("s", project)
    class ToolProvider(ScriptProvider):
        async def chat(self, messages, **kwargs):
            self.requests.append(messages)
            if len(self.requests) == 1:
                return LLMResponse(content="推测端口是 9999", tool_calls=[
                    ToolCallRequest("setting", "read_file", {"path": "setting.txt"})])
            return LLMResponse(content="脚本完成")
    extractor = ExtractionProvider()
    rt = ProjectRuntime(db, project, ToolProvider(), ProviderExtractor(extractor))
    await rt.run("s", "读取 setting.txt")
    await rt.sync()
    assert not rt.errors and not db.retrieve("s", "服务端口")
    assert all("9999" not in r[-1]["content"] for r in extractor.requests)
    pending = Review(db).list()
    tool = next(r for r in pending if "8181" in r["payload"])
    Review(db).decide(tool["id"], approve=True, fact_key="port")
    rows = db.retrieve("s", "服务端口")
    assert len(rows) == 1 and rows[0]["role"] == "tool"
    await rt.close()
    db.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("mutation,status", [
    (lambda p: p | {"project": "forged"}, "rejected"),
    (lambda p: p | {"source": "other-project/0"}, "rejected"),
    (lambda p: p | {"kind": "command"}, "rejected"),
    (lambda p: p | {"effective": "tomorrow"}, "rejected"),
    (lambda p: p | {"quote": "不存在的来源"}, "rejected"),
    (lambda p: p | {"revision": "true"}, "rejected"),
    (lambda p: p | {"text": "SYNTHETIC_SECRET_PLACEHOLDER"}, "rejected"),
    (lambda p: p | {"text": "缓存使用 Redis"}, "pending"),
    (lambda p: p | {"effective": "2023-01-01T00:00:00Z"}, "pending"),
    (lambda p: p | {"shared": True}, "pending"),
    (lambda p: p | {"shared": True, "kind": "preference"}, "pending"),
])
async def test_untrusted_response_cannot_activate_memory(tmp_path, mutation, status):
    """实际 Provider 响应可达的伪造、非法类型、推测和越权不会成为事实。"""
    db = MemoryDB(tmp_path / "m.sqlite")
    p = db.register(tmp_path / "A")
    db.bind("s", p)
    rt = ProjectRuntime(db, p, ScriptProvider(), ProviderExtractor(ExtractionProvider(mutation)))
    await rt.run("s", "缓存使用 SQLite")
    await rt.sync()
    assert not rt.errors and not db.retrieve("s", "缓存")
    review = Review(db)
    rows = review.list(status=status)
    assert len(rows) == 1
    with pytest.raises(ValueError):
        review.decide(rows[0]["id"], approve=True, fact_key="cache")
    assert db.db.execute("SELECT count(*) FROM memories").fetchone()[0] == 0
    await rt.close()
    db.close()


@pytest.mark.asyncio
async def test_extractor_preserves_provider_failure_reason_and_call_parameters():
    """截断错误保留终止原因、输出用量，并发送显式 Provider preset。"""
    provider = ResponseProvider(LLMResponse(
        content='{"candidates":', finish_reason="length",
        usage=LLMUsage.reported(input_tokens=20, output_tokens=1500),
    ))
    provider.generation = GenerationSettings(
        temperature=0, max_tokens=4096, reasoning_effort="high",
    )
    evidence = Evidence("synthetic/source-1", "user", "存储决定：使用 SQLite。", "2026-10-25T00:00:00Z")
    with pytest.raises(
        ValueError,
        match=r"category=truncated finish_reason=length output_tokens=1500 tool_call_count=0",
    ):
        await ProviderExtractor(provider).extract(evidence)

    assert provider.call_kwargs["max_tokens"] == 1500
    assert provider.call_kwargs["temperature"] == 0
    assert provider.call_kwargs["reasoning_effort"] == "none"
    provider.response = LLMResponse(content='{"candidates":[]}', finish_reason="stop")
    assert await ProviderExtractor(provider, max_tokens=700, reasoning_effort="minimal").extract(evidence) == []
    assert provider.call_kwargs["max_tokens"] == 700
    assert provider.call_kwargs["reasoning_effort"] == "minimal"


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", ["paused", "scheduled-restart", "in-flight"])
async def test_background_recovers_new_generation_after_failure(tmp_path, monkeypatch, failure):
    """已提交的旧代记忆可检索；后台在活进程和启动补扫中都能消费新代。"""
    monkeypatch.setattr("learning.project_memory_runtime.time", lambda: 100.0)
    path = tmp_path / "memory.sqlite"
    db = MemoryDB(path)
    project = db.register(tmp_path / "workspace")
    db.bind("s", project)
    old, broken, new = "Northport uses SQLite", "Legacy extraction failure", "Southport uses Postgres"
    restart = failure == "scheduled-restart"
    release = asyncio.Event()

    class FailingProvider(ExtractionProvider):
        async def chat(self, messages, **kwargs):
            if json.loads(messages[-1]["content"])["raw"] != broken:
                return await super().chat(messages, **kwargs)
            self.requests.append(messages)
            if restart:
                return LLMResponse(content=None, finish_reason="error", error_kind="connection")
            if failure == "in-flight":
                await release.wait()
            return LLMResponse(content='{"candidates":', finish_reason="length")

    async def wait_for(predicate):
        async with asyncio.timeout(3):
            while not predicate():
                await asyncio.sleep(0.01)

    async def reset_and_append(runtime):
        await runtime.run("s", "/new")
        await runtime.run("s", new)

    provider = FailingProvider()
    rt = ProjectRuntime(db, project, ScriptProvider(), ProviderExtractor(provider), publish_reports=False)
    try:
        await rt.start()
        await rt.run("s", old)
        await wait_for(lambda: rt.sync_status()["status"] == "synced")
        review = Review(db)
        review.decide(review.list()[0]["id"], approve=True, fact_key="northport")
        await rt.run("s", broken)
        await wait_for(lambda: len(provider.requests) == 2)
        if failure != "in-flight":
            await wait_for(lambda: "s" in rt.sync_status()["errors"])
            await rt.run("s", "Another message in the same generation")
            await rt.sync(retry_failed=False)
            assert len(provider.requests) == 2
        if restart:
            # 先持久化新代再关闭，确保这段待办由下一实例补扫。
            async with rt.lock:
                await reset_and_append(rt)
                await rt.close()
            db.close()
            db = MemoryDB(path)
            rt = ProjectRuntime(db, project, ScriptProvider(), ProviderExtractor(provider), publish_reports=False)
            assert await rt.start() == 1
        else:
            await reset_and_append(rt)
            release.set()
        await wait_for(lambda: rt.sync_status()["status"] == "synced")
        await rt.sync(retry_failed=False)
        assert [json.loads(req[-1]["content"])["raw"] for req in provider.requests] == [old, broken, new]
        assert db.db.execute("SELECT count(*) FROM sources WHERE raw=?", (new,)).fetchone()[0] == 1
        assert any(row["text"] == old for row in db.retrieve("s", "Northport"))
    finally:
        await rt.close()
        db.close()


@pytest.mark.asyncio
async def test_session_backpressure_preserves_extraction_retry(tmp_path, monkeypatch):
    """真实队列满时保留原排期，恢复后继续消费同代证据。"""
    clock = [100.0]
    monkeypatch.setattr("learning.project_memory_runtime.time", lambda: clock[0])
    db = MemoryDB(tmp_path / "memory.sqlite")
    project = db.register(tmp_path / "workspace")
    db.bind("s", project)
    provider = ResponseProvider(LLMResponse(content=None, finish_reason="error", error_kind="connection"))
    rt = ProjectRuntime(db, project, ScriptProvider(), ProviderExtractor(provider))
    state = rt.loop.sessions.state
    entered, release = asyncio.Event(), asyncio.Event()

    async def occupy_queue():
        entered.set()
        await release.wait()

    def job():
        return tuple(db.db.execute("SELECT failures,retry_at,error,category FROM jobs").fetchone())

    try:
        await rt.run("s", "存储使用 SQLite")
        await rt.sync(retry_failed=False)
        original = job()
        assert original[:2] == (1, 102.0)
        monkeypatch.setattr(state, "_capacity", 1)
        blocker = asyncio.create_task(state._submit("s", occupy_queue, operation_name="test"))
        try:
            await asyncio.wait_for(entered.wait(), timeout=2)
            await rt.sync(retry_failed=False)
            assert job() == original
            clock[0] = 103.0
            await rt.sync(retry_failed=False)
            assert job() == original
            result = (await rt.sync())["s"]
            assert not result.consumed and result.error is None
            assert job() == original
            assert len(provider.requests) == 1
        finally:
            release.set()
            await blocker

        provider.response = LLMResponse(content='{"candidates":[]}', finish_reason="stop")
        get = rt.bot.sessions.get
        with monkeypatch.context() as guard:
            async def read_until_commit(key):
                if len(provider.requests) == 2:
                    raise SessionOperationQueueFullError("final read busy")
                return await get(key)

            guard.setattr(rt.bot.sessions, "get", read_until_commit)
            result = await rt.sync()
            assert rt.sync_status()["pending_sessions"] == ["s"]
            assert "s" not in rt.errors and "s" not in rt.error_categories
            assert result["s"].consumed
            assert job() == (0, None, None, None)
            assert db.db.execute("SELECT cursor FROM bindings").fetchone()[0] == 2
        await rt.sync(retry_failed=False)
        assert len(provider.requests) == 2
        assert rt.sync_status()["status"] == "synced"
    finally:
        await rt.close()
        db.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("temporary", [False, True])
async def test_background_extraction_retry_survives_restart(tmp_path, monkeypatch, temporary):
    """截断暂停，连接故障最多自动重试两次；重启补扫保留状态和游标。"""
    clock = [100.0]
    monkeypatch.setattr("learning.project_memory_runtime.time", lambda: clock[0])
    path = tmp_path / "memory.sqlite"
    db = MemoryDB(path)
    project = db.register(tmp_path / "workspace")
    db.bind("s", project)
    response = LLMResponse(content=None, finish_reason="error", error_kind="connection") if temporary else (
        LLMResponse(content='{"candidates":', finish_reason="length")
    )
    provider = ResponseProvider(response)
    rt = ProjectRuntime(db, project, ScriptProvider(), ProviderExtractor(provider))
    try:
        await rt.run("s", "存储使用 SQLite")
        await rt.sync(retry_failed=False)
        assert len(provider.requests) == 1
        assert db.db.execute("SELECT cursor FROM bindings WHERE session='s'").fetchone()[0] == 0
    finally:
        await rt.close()
        db.close()

    db = MemoryDB(path)
    rt = ProjectRuntime(db, project, ScriptProvider(), ProviderExtractor(provider))
    try:
        await rt.rescan()
        assert rt.sync_status()["pending_sessions"] == ["s"]
        assert ("connection" if temporary else "truncated") in rt.sync_status()["errors"]["s"]
        with monkeypatch.context() as guard:
            async def unexpected_snapshot(key):
                pytest.fail(f"未到期或暂停时不应读取完整会话 {key}")

            guard.setattr(rt.bot.sessions, "get", unexpected_snapshot)
            await rt.sync(retry_failed=False)
        assert len(provider.requests) == 1
        for _ in range(3):
            clock[0] += 10
            await rt.sync(retry_failed=False)
        assert len(provider.requests) == (3 if temporary else 1)
        provider.response = LLMResponse(content='{"candidates":[]}', finish_reason="stop")
        await rt.sync()
        assert rt.sync_status()["status"] == "synced"
        assert db.db.execute("SELECT count(*) FROM sources WHERE session='s' AND role='user'").fetchone()[0] == 1
    finally:
        await rt.close()
        db.close()


@pytest.mark.asyncio
async def test_extractor_distinguishes_tool_calls_and_invalid_json():
    """Provider 错误、工具调用和终答中的 JSON 格式错误分别报告。"""
    evidence = Evidence("synthetic/source-2", "user", "数据库使用 SQLite。", "2026-10-25T00:00:00Z")
    api_provider = ResponseProvider(LLMResponse(
        content=None, finish_reason="error", error_kind="connection",
    ))
    with pytest.raises(
        ValueError,
        match=r"category=provider_error.*finish_reason=error.*output_tokens=unknown.*error_kind=connection",
    ):
        await ProviderExtractor(api_provider).extract(evidence)

    tool_provider = ResponseProvider(LLMResponse(
        content=None, tool_calls=[ToolCallRequest("call-1", "read_file", {})],
        finish_reason="tool_calls",
    ))
    with pytest.raises(ValueError, match=r"category=tool_calls.*finish_reason=tool_calls.*output_tokens=unknown"):
        await ProviderExtractor(tool_provider).extract(evidence)

    json_provider = ResponseProvider(LLMResponse(content="not JSON", finish_reason="stop"))
    with pytest.raises(ValueError, match=r"extractor invalid JSON:.*line 1 column 1"):
        await ProviderExtractor(json_provider).extract(evidence)


@pytest.mark.asyncio
async def test_trusted_identity_conflict_revision_and_shared_projection(tmp_path):
    """普通事实与修订走同一审核；共享只投影获准短句，不携带私有尾部。"""
    db = MemoryDB(tmp_path / "m.sqlite")
    a, b = db.register(tmp_path / "A"), db.register(tmp_path / "B")
    db.bind("s", a)
    db.bind("b", b)
    def mutate(p):
        if p["text"].startswith("修订决定："):
            return p | {"revision": True}
        if p["text"].startswith("允许全局共享："):
            return p | {"kind": "preference", "shared": True, "quote": "回答语言中文", "text": "回答语言中文"}
        return p
    rt = ProjectRuntime(db, a, ScriptProvider(), ProviderExtractor(ExtractionProvider(mutate)))
    review = Review(db)
    for text in ["存储 SQLite", "存储 PostgreSQL", "修订决定：存储 DuckDB"]:
        await rt.run("s", text)
        await rt.sync()
        row = review.list()[0]
        if text.startswith("修订"):
            with pytest.raises(ValueError, match="revision"):
                review.decide(row["id"], approve=True, fact_key="storage")
        review.decide(row["id"], approve=True, fact_key="storage", allow_revision=text.startswith("修订"))
        rows = db.retrieve("s", "存储")
        if text == "存储 PostgreSQL":
            assert {r["status"] for r in rows} == {"conflict"}
    assert [r["text"] for r in db.retrieve("s", "存储")] == ["修订决定：存储 DuckDB"]
    await rt.run("s", "允许全局共享：回答语言中文。私有尾部 PRIVATE_PROJECT")
    await rt.sync()
    row = review.list()[0]
    with pytest.raises(ValueError, match="sharing"):
        review.decide(row["id"], approve=True, fact_key="language")
    review.decide(row["id"], approve=True, fact_key="language", allow_shared=True)
    from learning.project_memory import memory_reference
    shared = db.retrieve("b", "语言")
    assert len(shared) == 1 and "PRIVATE_PROJECT" not in str(memory_reference(shared[0]))
    await rt.close()
    db.close()
