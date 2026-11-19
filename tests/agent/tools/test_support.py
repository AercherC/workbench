"""覆盖自然语言工单入口、证据约束和真实 GitHub 请求形状。"""

import json
import sqlite3

import httpx
import pytest

from nanobot.agent.loop import AgentLoop
from nanobot.agent.tools.context import RequestContext, request_context
from nanobot.bus import MessageBus
from nanobot.bus.events import INBOUND_META_SUPPORT_REVIEW, InboundMessage
from nanobot.command.router import CommandContext
from nanobot.config.schema import ToolsConfig
from nanobot.providers.base import LLMProvider, LLMResponse, ToolCallRequest
from nanobot.session.display_history import HISTORY_GENERATION_METADATA_KEY
from nanobot.session.keys import UNIFIED_SESSION_KEY
from nanobot.session.manager import SessionManager
from nanobot.session.recovery import RECOVERY_INBOUND_METADATA_KEY
from nanobot.support import github as github_api

ISSUE_FIELDS = {
    "title": "Webhook 返回 500",
    "actual_behavior": "版本 1.2.0 返回 500。",
    "expected_behavior": "允许空描述，返回 200。",
    "reproduction": "在 1.2.0 提交空描述。",
    "open_questions": "确认旧版本行为。",
}
LOOKUP = {"request_id": "req-demo-01", "search_terms": ["Webhook", "description"]}


class TriageProvider(LLMProvider):
    """固定工具选择驱动真实 AgentLoop，验证输入与工具结果的交接。"""

    def __init__(self, decision):
        super().__init__(provider_name="scripted")
        self.decision = decision

    def get_default_model(self):
        return "scripted"

    async def chat(self, messages, tools=None, **kwargs):
        # 校验每次请求实际送模的工具，避免新增工具扩大客服工具集。
        assert {t["function"]["name"] for t in tools or []} == {
            "collect_support_evidence", "draft_support_triage", "read_support_triage", "preview_support_draft",
            "search_sessions", "read_session",
        }
        results = [message for message in messages if message["role"] == "tool"]
        if not results:
            args = {} if self.decision == "ask_customer" else LOOKUP
            return LLMResponse(content=None, tool_calls=[ToolCallRequest("lookup", "collect_support_evidence", args)])
        result = json.loads(results[-1]["content"])
        if len(results) == 1:
            args = {"case_id": result["case_id"], "decision": self.decision}
            if self.decision == "ask_customer":
                assert result["request"] is None
                assert result["issue_candidates"] == []
                args["summary"] = "请提供失败请求的 request ID。"
            elif self.decision == "link_issue":
                similar, match = result["issue_candidates"]
                assert similar["number"] == 11 and "签名" in similar["excerpt"]
                assert match["number"] == 12 and match["state"] == "closed"
                assert "空 description" in match["excerpt"]
                args.update(summary="与 #12 描述的现象匹配。", issue_number=12)
            else:
                assert result["request"]["version"] == "1.2.0"
                assert "secret" not in result["request"]
                args.update(summary="升级后可选字段为空时返回 500。", issue_draft=ISSUE_FIELDS)
            return LLMResponse(content=None, tool_calls=[ToolCallRequest("draft", "draft_support_triage", args)])
        if self.decision == "draft_issue" and len(results) == 2:
            return LLMResponse(content=None, tool_calls=[ToolCallRequest(
                "preview", "preview_support_draft", {"case_id": result["case_id"]},
            )])
        draft = json.loads(results[1]["content"])
        return LLMResponse(content=json.dumps({"draft": draft, "preview": result if len(results) == 3 else None},
                                              ensure_ascii=False))


@pytest.fixture
def setup_support(tmp_path, monkeypatch):
    """日志走本地文件，GitHub 走校验请求参数的离线 HTTP 后端。"""
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "support-requests.jsonl").write_text(json.dumps({
        "request_id": "req-demo-01", "occurred_at": "2026-11-14T09:30:00+08:00",
        "version": "1.2.0", "error_summary": "Webhook 500 when description is empty.",
        "secret": "fixture-only-unexported-field",
    }), encoding="utf-8")
    calls = []

    monkeypatch.delenv("NANOBOT_SUPPORT_GITHUB_TOKEN", raising=False)

    def github(request):
        calls.append(request.method)
        assert request.method == "GET"
        assert request.url.host == "api.github.com"
        assert request.url.path == "/search/issues"
        assert request.url.params["q"] == 'repo:example/demo is:issue in:title "Webhook" "description"'
        assert request.url.params["per_page"] == "20"
        assert "authorization" not in request.headers
        return httpx.Response(200, json={"items": [
            {"number": 11, "title": "Webhook error with description", "state": "open", "body": "只在签名校验时发生。"},
            {"number": 12, "title": "Webhook error with empty description", "state": "closed",
             "body": "1.2.0 的空 description 返回 500。"},
        ]})

    monkeypatch.setattr(github_api, "PinnedDNSAsyncTransport", lambda: httpx.MockTransport(github))
    config = ToolsConfig.model_validate({"support": {"enabled": True, "githubRepository": "example/demo"}})
    sessions = SessionManager(workspace, sessions_root=tmp_path / "state")
    return workspace, config, sessions, calls


@pytest.mark.parametrize("decision", ["ask_customer", "link_issue", "draft_issue"])
async def test_natural_language_ticket_saves_reviewable_draft(setup_support, decision):
    """启用客服后直接用固定工具集完成自然语言研判。"""
    workspace, config, sessions, calls = setup_support
    provider = TriageProvider(decision)
    loop = AgentLoop(bus=MessageBus(), provider=provider, workspace=workspace,
                     session_manager=sessions, tools_config=config)
    msg = "请帮我研判客户的 Webhook 500 工单。"
    if decision != "ask_customer":
        msg += "失败请求 ID 是 req-demo-01。"
    reply = await loop.process_direct(msg, session_key="cli:support")
    assert reply is not None
    response = json.loads(reply.content)
    draft = response["draft"]
    assert draft["decision"] == decision and draft["revision"] == 1
    assert calls == ([] if decision == "ask_customer" else ["GET"])
    if decision == "draft_issue":
        assert draft["issue_draft"] == ISSUE_FIELDS
        preview = response["preview"]
        assert preview["repository"] == "example/demo" and preview["title"] == ISSUE_FIELDS["title"]
        assert preview["body"] == draft["issue_preview"]["body"]
        assert "req-demo-01" in preview["body"] and "确认旧版本行为" in preview["body"]

    # 从新的运行时读回工单，证明可复核内容由业务存储持有。
    restarted = AgentLoop(bus=MessageBus(), provider=provider, workspace=workspace,
                          session_manager=SessionManager(workspace, sessions_root=sessions.sessions_dir.parent),
                          tools_config=config)
    session = restarted.sessions.get_or_create("cli:support")
    with request_context(RequestContext("cli", "support", session_key=session.key,
                                        session_generation=session.generation)):
        status = await restarted.tools.execute("read_support_triage", {"case_id": draft["case_id"]})
    assert json.loads(status)["latest_draft"] == draft


async def test_cannot_draft_without_evidence_or_use_an_unverified_issue(setup_support):
    workspace, config, sessions, _ = setup_support
    loop = AgentLoop(bus=MessageBus(), provider=TriageProvider("ask_customer"), workspace=workspace,
                     session_manager=sessions, tools_config=config)
    with request_context(RequestContext("cli", "support", session_key="cli:support", session_generation="one")):
        result = await loop.tools.execute("collect_support_evidence", {})
        case_id = json.loads(result)["case_id"]
        question = await loop.tools.execute("draft_support_triage", {
            "case_id": case_id, "decision": "ask_customer", "summary": "请提供请求 ID。",
        })
        assert json.loads(question)["revision"] == 1
        missing = await loop.tools.execute("draft_support_triage", {
            "case_id": case_id, "decision": "draft_issue", "summary": "500", "issue_draft": ISSUE_FIELDS,
        })
        assert missing.is_error and "请求证据" in missing
        await loop.tools.execute("collect_support_evidence", {"case_id": case_id, **LOOKUP})
        incomplete = await loop.tools.execute("draft_support_triage", {
            "case_id": case_id, "decision": "draft_issue", "summary": "500",
            "issue_draft": {**ISSUE_FIELDS, "expected_behavior": "   "},
        })
        assert incomplete.is_error and "预期行为" in incomplete
        unverified = await loop.tools.execute("draft_support_triage", {
            "case_id": case_id, "decision": "link_issue", "summary": "错误地关联 PR", "issue_number": 13,
        })
        assert unverified.is_error and "查询结果" in unverified
        valid = await loop.tools.execute("draft_support_triage", {
            "case_id": case_id, "decision": "link_issue", "summary": "已有同类问题", "issue_number": 12,
        })
        revised = json.loads(valid)
        assert revised["issue"]["number"] == 12 and revised["revision"] == 2

    with request_context(RequestContext("cli", "support", session_key="cli:support", session_generation="two")):
        denied = await loop.tools.execute("read_support_triage", {"case_id": case_id})
    assert denied.is_error


def test_support_tools_are_absent_in_default_configuration(tmp_path):
    """通用实例继续注册终端和会话工具。"""
    workspace = tmp_path / "workspace"
    sessions = SessionManager(workspace, sessions_root=tmp_path / "state")
    loop = AgentLoop(bus=MessageBus(), provider=TriageProvider("ask_customer"), workspace=workspace,
                     session_manager=sessions, tools_config=ToolsConfig())
    assert not set(loop.tools.tool_names) & {
        "collect_support_evidence", "draft_support_triage", "read_support_triage", "preview_support_draft",
    }
    assert {"exec", "search_sessions", "read_session"} <= set(loop.tools.tool_names)


@pytest.mark.parametrize("key", ["websocket:support", UNIFIED_SESSION_KEY])
async def test_webui_confirmation_requires_current_preview_and_is_idempotent(setup_support, key):
    """通过真实命令路由确认冻结内容，重启后返回原记录。"""
    workspace, config, sessions, calls = setup_support
    loop = AgentLoop(bus=MessageBus(), provider=TriageProvider("draft_issue"), workspace=workspace,
                     session_manager=sessions, tools_config=config)
    session = sessions.get_or_create(key)
    sessions.save(session)
    trusted = {INBOUND_META_SUPPORT_REVIEW: True, HISTORY_GENERATION_METADATA_KEY: session.generation}

    def tool_context():
        return request_context(RequestContext("websocket", "support", session_key=key,
                                              session_generation=session.generation, metadata=trusted))

    async def command(text, *, metadata=None, is_user=True, chat_id="support"):
        msg = InboundMessage("websocket", "user", chat_id, text, metadata=metadata or {})
        reply = await loop.commands.dispatch(CommandContext(msg, session, key, text, loop=loop,
                                                            is_user_turn=is_user))
        return reply.content

    with tool_context():
        collected = await loop.tools.execute("collect_support_evidence", LOOKUP)
        case_id = json.loads(collected)["case_id"]
        params = {"case_id": case_id, "decision": "draft_issue", "summary": "Webhook 500"}
        await loop.tools.execute("draft_support_triage", {**params, "issue_draft": ISSUE_FIELDS})
        assert "请先预览" in await command(f"/support confirm {case_id} 1", metadata=trusted)
        result = await loop.tools.execute("preview_support_draft", {"case_id": case_id})
        preview = json.loads(result)
        queued = loop.bus.outbound.get_nowait()
        assert queued.chat_id == "support" and queued.metadata[HISTORY_GENERATION_METADATA_KEY] == session.generation
        assert preview["body"] in queued.content and preview["confirm_command"] in queued.content
        assert "请在工单所在" in await command(preview["confirm_command"], metadata={"webui": True})
        assert "请在工单所在" in await command(preview["confirm_command"], metadata=trusted, is_user=False)
        assert "找不到" in await command(preview["confirm_command"], metadata=trusted, chat_id="other-chat")
        assert "请在工单所在" in await command(preview["confirm_command"], metadata={
            **trusted, RECOVERY_INBOUND_METADATA_KEY: "recovery",
        })
        await loop.tools.execute("draft_support_triage", {
            **params, "issue_draft": {**ISSUE_FIELDS, "title": "Webhook 处理旧负载时返回 500"},
        })
        assert "草稿版本已更新" in await command(preview["confirm_command"], metadata=trusted)
        assert "请先预览" in await command(f"/support confirm {case_id} 2", metadata=trusted)
        rendered = await command(f"/support preview {case_id}", metadata=trusted)
        assert "Webhook 处理旧负载时返回 500" in rendered
        confirm = f"/support confirm {case_id} 2"
        assert "第 2 版已确认" in await command(confirm, metadata=trusted)
        result = await loop.tools.execute("read_support_triage", {"case_id": case_id})
        review = json.loads(result)["review"]
        assert review["revision"] == 2 and review["confirmed_at"]

    restarted = SessionManager(workspace, sessions_root=sessions.sessions_dir.parent)
    session = restarted.get_or_create(key)
    loop = AgentLoop(bus=MessageBus(), provider=TriageProvider("draft_issue"), workspace=workspace,
                     session_manager=restarted, tools_config=config)
    assert "第 2 版已确认" in await command(confirm, metadata=trusted)
    with tool_context():
        result = await loop.tools.execute("read_support_triage", {"case_id": case_id})
    assert json.loads(result)["review"] == review
    assert calls == ["GET"]


async def test_unstructured_draft_remains_readable_after_upgrade(setup_support):
    """旧 SQLite 文件可继续读，补齐字段生成新版后才进入复核。"""
    workspace, config, sessions, _ = setup_support
    case_id = "a" * 32
    key = "cli:old"
    session = sessions.get_or_create(key)
    with sqlite3.connect(sessions.sessions_dir / "support.sqlite3") as db:
        db.executescript("""
            CREATE TABLE support_cases (id TEXT PRIMARY KEY, owner TEXT, repository TEXT, evidence TEXT);
            CREATE TABLE support_drafts (case_id TEXT, revision INTEGER, draft TEXT, PRIMARY KEY (case_id, revision));
        """)
        db.execute("INSERT INTO support_cases VALUES (?, ?, ?, ?)", (
            case_id, json.dumps([key, session.generation]), "example/demo",
            json.dumps({"request_id": None, "request": None, "recent_open_issues": [
                {"number": 12, "title": "旧候选", "url": "https://github.com/example/demo/issues/12"},
            ]}),
        ))
        db.execute("INSERT INTO support_drafts VALUES (?, 1, ?)", (
            case_id, json.dumps({"decision": "draft_issue", "reproduction": "old steps", "revision": 1}),
        ))
    loop = AgentLoop(bus=MessageBus(), provider=TriageProvider("draft_issue"), workspace=workspace,
                     session_manager=sessions, tools_config=config)
    with request_context(RequestContext("cli", "old", session_key=key, session_generation=session.generation)):
        status = await loop.tools.execute("read_support_triage", {"case_id": case_id})
        saved = json.loads(status)
        assert saved["latest_draft"]["reproduction"] == "old steps"
        assert saved["evidence"]["issue_candidates"][0]["number"] == 12
        preview = await loop.tools.execute("preview_support_draft", {"case_id": case_id})
        assert preview.is_error and "完整字段" in preview


@pytest.mark.parametrize("first_response", ["created", "lost_after_create", "lost_before_create", "rejected"])
async def test_support_confirmation_delivers_or_reconciles_frozen_issue(setup_support, monkeypatch, first_response):
    """走自然语言研判与可信命令，在 HTTP 边界验证创建和核对行为。"""
    workspace, config, sessions, _ = setup_support
    loop = AgentLoop(bus=MessageBus(), provider=TriageProvider("draft_issue"), workspace=workspace,
                     session_manager=sessions, tools_config=config)
    # 使用 WebUI 会话键运行同一研判入口，确认由可信命令单独准入。
    key = "websocket:support"
    reply = await loop.process_direct("请研判 Webhook 500，失败请求 ID 是 req-demo-01。", session_key=key)
    assert reply is not None
    preview = json.loads(reply.content)["preview"]
    session = sessions.get_or_create(key)
    trusted = {INBOUND_META_SUPPORT_REVIEW: True, HISTORY_GENERATION_METADATA_KEY: session.generation}
    command = preview["confirm_command"]
    writes = []
    queries = []
    monkeypatch.setenv("NANOBOT_SUPPORT_GITHUB_TOKEN", "test-fixture-token")

    def remote(request):
        assert request.url.path == "/repos/example/demo/issues"
        assert request.headers["authorization"] == "Bearer test-fixture-token"
        if request.method == "POST":
            writes.append(json.loads(request.content))
            if len(writes) == 1:
                if first_response == "rejected":
                    return httpx.Response(403)
                if first_response.startswith("lost_"):
                    raise httpx.ReadTimeout("fixture lost write response", request=request)
            return httpx.Response(201, json={"number": 25})
        queries.append(request.url.params["state"])
        return httpx.Response(200, json=[{"number": 25, "body": writes[0]["body"]}]
                              if first_response == "lost_after_create" else [])

    monkeypatch.setattr(github_api, "PinnedDNSAsyncTransport", lambda: httpx.MockTransport(remote))

    async def dispatch(command, metadata):
        msg = InboundMessage("websocket", "user", "support", command, metadata=metadata)
        response = await loop.commands.dispatch(CommandContext(msg, session, key, command, loop=loop,
                                                                is_user_turn=True))
        return response.content

    assert "请在工单所在" in await dispatch(command, {"webui": True})
    assert writes == []
    # 仅返回给模型的预览没有进入 WebUI；必须先经用户命令展示冻结内容。
    assert not preview["preview_queued_in_webui"]
    assert "请先预览" in await dispatch(command, trusted)
    assert writes == []
    assert preview["body"] in await dispatch(f"/support preview {preview['case_id']}", trusted)
    first = await dispatch(command, trusted)
    if first_response.startswith("lost_"):
        assert "结果待确认" in first
    elif first_response == "rejected":
        assert "HTTP 403" in first
    else:
        assert "Issue #25" in first
    second = await dispatch(command, trusted)
    if first_response == "lost_before_create":
        assert "结果待确认" in second
    else:
        assert "https://github.com/example/demo/issues/25" in second
        assert ("已提交过" in second) == (first_response == "created")
    assert writes == [{"title": preview["title"], "body": preview["body"]}] * (
        2 if first_response == "rejected" else 1
    )
    assert queries == (["all"] if first_response.startswith("lost_") else [])
    with request_context(RequestContext("cli", "support", session_key=key, session_generation=session.generation)):
        status = await loop.tools.execute("read_support_triage", {"case_id": preview["case_id"]})
    delivery = json.loads(status)["delivery"]
    assert delivery["revision"] == preview["revision"]
    assert delivery["status"] == ("pending" if first_response == "lost_before_create" else "published")


async def test_support_search_distinguishes_missing_logs_and_remote_failure(setup_support, monkeypatch):
    """没查到日志直接补问，远端限流须报告失败，供诊断时区分。"""
    workspace, config, sessions, calls = setup_support
    loop = AgentLoop(bus=MessageBus(), provider=TriageProvider("ask_customer"), workspace=workspace,
                     session_manager=sessions, tools_config=config)
    with request_context(RequestContext("cli", "support", session_key="cli:support", session_generation="one")):
        missing = await loop.tools.execute("collect_support_evidence", {**LOOKUP, "request_id": "missing"})
        assert json.loads(missing)["request"] is None
        assert json.loads(missing)["issue_candidates"] == []
        assert calls == []

        def rate_limited(request):
            calls.append(request.method)
            return httpx.Response(403)

        monkeypatch.setattr(github_api, "PinnedDNSAsyncTransport", lambda: httpx.MockTransport(rate_limited))
        failed = await loop.tools.execute("collect_support_evidence", LOOKUP)
        assert failed.is_error and "GitHub Issue 查重失败（HTTP 403）" in failed
        assert calls == ["GET"]


async def test_support_search_retains_lower_ranked_candidates(setup_support, monkeypatch):
    """去掉仓库名和短语修饰语，保留排在前五之外的闭单证据。"""
    workspace, config, sessions, _ = setup_support
    loop = AgentLoop(bus=MessageBus(), provider=TriageProvider("link_issue"), workspace=workspace,
                     session_manager=sessions, tools_config=config)

    def github(request):
        assert request.url.params["q"] == 'repo:example/demo is:issue in:title "Webhook"'
        items = [{"number": number, "title": "Webhook error", "state": "open"} for number in range(20, 33)]
        items.append({"number": 12, "title": "Webhook processing fails", "state": "closed",
                      "body": "空描述触发 500。" + "更多内容" * 100})
        return httpx.Response(200, json={"items": items[:int(request.url.params["per_page"])]})

    monkeypatch.setattr(github_api, "PinnedDNSAsyncTransport", lambda: httpx.MockTransport(github))
    with request_context(RequestContext("cli", "support", session_key="cli:support", session_generation="one")):
        result = await loop.tools.execute("collect_support_evidence", {
            "request_id": "req-demo-01", "search_terms": ["DEMO", "outgoing Webhook"],
        })
    candidate = json.loads(result)["issue_candidates"][-1]
    assert candidate["number"] == 12 and candidate["state"] == "closed"
    assert candidate["excerpt"].startswith("空描述触发 500。") and len(candidate["excerpt"]) < 300
