"""普通自然语言任务的计划保存、恢复及会话重置合同。"""

import sys
from typing import Any

import pytest

from agent.session_helpers import run_session, visible_message
from nanobot.agent.loop import AgentLoop
from nanobot.bus.events import InboundMessage
from nanobot.bus.queue import MessageBus
from nanobot.nanobot import Nanobot
from nanobot.providers.base import LLMProvider, LLMResponse, ToolCallRequest
from nanobot.session.manager import SessionManager
from nanobot.webui.session_projection import WebUISessionProjection


class PlanningProvider(LLMProvider):
    """固定工具调用，用实际 Agent 路径检验模型可见的计划与持久状态。"""

    def __init__(self, *, resume: bool = False):
        super().__init__(provider_name="scripted")
        self.resume = resume
        self.calls = 0

    def get_default_model(self) -> str:
        return "scripted"

    async def chat(self, messages: list[dict[str, Any]], tools=None, **kwargs: Any) -> LLMResponse:
        self.calls += 1
        if self.calls > 1:
            return LLMResponse(content="已记录执行结果。")
        assert any(tool["function"]["name"] == "update_plan" for tool in tools or [])
        if self.resume:
            assert any(
                "Saved execution checklist" in message["content"]
                and "运行回归测试" in message["content"]
                for message in messages if isinstance(message.get("content"), str)
            )
        return LLMResponse(content=None, tool_calls=[ToolCallRequest(
            "resume-plan" if self.resume else "start-plan",
            "update_plan",
            {"objective": "修复日期解析", "steps": [
                {"title": "复现失败", "status": "completed"},
                {"title": "修改实现", "status": "completed"},
                {"title": "运行回归测试", "status": "completed" if self.resume else "blocked"},
            ]},
        )])


class TurnScript(PlanningProvider):
    """记录有工具的执行和无工具的收尾，避免把后者误计为自动续跑。"""

    def __init__(self, responses: list[LLMResponse]):
        super().__init__()
        self.responses = iter(responses)
        self.tool_capable: list[bool] = []
        self.prompts: list[list[dict[str, Any]]] = []

    async def chat(self, messages: list[dict[str, Any]], tools=None, **kwargs: Any) -> LLMResponse:
        self.tool_capable.append(bool(tools))
        self.prompts.append(messages)
        return next(self.responses)


def tool_response(call_id: str, name: str, arguments: dict[str, Any]) -> LLMResponse:
    """模拟模型请求调用真实注册工具。"""
    return LLMResponse(content=None, tool_calls=[ToolCallRequest(call_id, name, arguments)])


def plan_response(call_id: str, first: str, second: str, third: str = "pending") -> LLMResponse:
    """为三个阶段生成固定的工具调用，运行时仍负责实际持久化。"""
    return tool_response(call_id, "update_plan", {
        "objective": "检查项目、核对文件内容并报告结果",
        "steps": [
            {"title": "检查目录", "status": first},
            {"title": "核对文件", "status": second},
            {"title": "报告结果", "status": third},
        ],
    })


@pytest.mark.parametrize("advances", [True, False])
async def test_natural_language_budget_continues_once_only_after_progress(tmp_path, advances) -> None:
    """同一条普通消息可续跑一次，只有计划更新或第二次触顶时正常收尾。"""
    responses = [
        plan_response("plan-start", "in_progress", "pending"),
        tool_response("inspect", "list_dir", {"path": "."}),
        plan_response("plan-progress", "completed", "in_progress")
        if advances else plan_response("plan-unchanged", "in_progress", "pending"),
    ]
    if advances:
        responses += [
            tool_response("read", "read_file", {"path": "sample.txt"}),
            plan_response("plan-read", "completed", "completed", "in_progress"),
            tool_response("check", "list_dir", {"path": "."}),
        ]
    responses.append(LLMResponse(content="已保存进度，报告尚未完成。"))
    provider = TurnScript(responses)
    (tmp_path / "sample.txt").write_text("fixture", encoding="utf-8")
    loop = AgentLoop(bus=MessageBus(), workspace=tmp_path, provider=provider, model="scripted", max_iterations=3)
    msg = InboundMessage(channel="cli", sender_id="user", chat_id="plan", content="检查项目和文件，然后报告结果。")
    try:
        await run_session(loop, msg)
        assert provider.tool_capable == [True] * (6 if advances else 3) + [False]
        if advances:
            assert "Continue the same user request" in str(provider.prompts[3])
        session = await loop.sessions.state.get(msg.session_key)
        assert [visible_message(row)["content"] for row in session.messages if row["role"] == "user"] == [msg.content]
        assert session.messages[-1]["content"] == "已保存进度，报告尚未完成。"
    finally:
        await loop.aclose()


async def test_identical_tool_errors_only_block_retry_in_mixed_batch(tmp_path) -> None:
    """阻断重复调用时仍执行同批的替代动作，随后允许重新检查已修复的路径。"""
    responses = [
        plan_response("plan-start", "completed", "in_progress"),
        *(tool_response(f"read-{attempt}", "read_file", {"path": "missing.txt"}) for attempt in range(3)),
        LLMResponse(content=None, tool_calls=[
            ToolCallRequest("replacement", "write_file", {"path": "missing.txt", "content": "replacement"}),
            *(ToolCallRequest(f"blocked-{n}", "read_file", {"path": "missing.txt"}) for n in range(3)),
        ]),
        tool_response("recovery", "read_file", {"path": "missing.txt"}),
        plan_response("plan-done", "completed", "completed", "completed"),
        LLMResponse(content="已核对。"),
    ]
    provider = TurnScript(responses)
    loop = AgentLoop(bus=MessageBus(), workspace=tmp_path, provider=provider, model="scripted")
    msg = InboundMessage(channel="cli", sender_id="user", chat_id="blocked", content="读取文件并报告。")
    try:
        await run_session(loop, msg)
        session = await loop.sessions.state.get(msg.session_key)
        assert "same error three times" in str(provider.prompts[4])
        state = await WebUISessionProjection(loop.sessions).persisted_goal_state(msg.session_key)
        assert state is not None
        observations = {row["tool_call_id"]: row["content"] for row in session.messages if row["role"] == "tool"}
        assert all("identical retry skipped" in observations[f"blocked-{n}"] for n in range(3))
        assert "replacement" in observations["recovery"]
        assert (tmp_path / "missing.txt").read_text(encoding="utf-8") == "replacement"
        assert session.messages[-1]["content"] == "已核对。"
        assert [step["status"] for step in state["plan"]["steps"]] == ["completed"] * 3
        assert session.metadata["_last_tool_execution"] == {
            "proposed": 8, "dispatched": 5, "succeeded": 2, "failed": 3,
            "blocked": 3, "not_dispatched": 0, "unknown": 0, "success_rate": 0.4,
        }
    finally:
        await loop.aclose()


async def test_failure_streak_and_tool_counts_span_one_natural_language_request(tmp_path) -> None:
    """触顶前两次失败和续跑中第三次合并，下一条用户消息重新计数。"""
    provider = TurnScript([
        plan_response("start", "in_progress", "pending"),
        tool_response("inspect", "list_dir", {"path": "."}),
        plan_response("progress", "completed", "in_progress"),
        *(tool_response(f"failed-{n}", "read_file", {"path": "missing.txt"}) for n in range(4)),
        plan_response("plan-blocked", "completed", "blocked"),
        LLMResponse(content="缺少文件，已保留进度。"),
        tool_response("read", "read_file", {"path": "sample.txt"}),
        LLMResponse(content="已读取替代文件。"),
    ])
    (tmp_path / "sample.txt").write_text("fixture", encoding="utf-8")
    loop = AgentLoop(bus=MessageBus(), workspace=tmp_path, provider=provider, model="scripted", max_iterations=5)
    first = InboundMessage(channel="cli", sender_id="user", chat_id="metrics", content="检查项目和文件，然后报告。")
    try:
        await run_session(loop, first)
        session = await loop.sessions.state.get(first.session_key)
        assert "Continue the same user request" in str(provider.prompts[5])
        assert "same error three times" in str(provider.prompts[6])
        assert session.metadata["_last_tool_execution"] == {
            "proposed": 5, "dispatched": 4, "succeeded": 1, "failed": 3,
            "blocked": 1, "not_dispatched": 0, "unknown": 0, "success_rate": 0.25,
        }
        assert sum(row["role"] == "tool" and row.get("name") == "read_file" for row in session.messages) == 4
        assert session.messages[-1]["content"] == "缺少文件，已保留进度。"

        second = InboundMessage(channel="cli", sender_id="user", chat_id="metrics", content="改读 sample.txt。")
        await run_session(loop, second)
        session = await loop.sessions.state.get(second.session_key)
        assert session.metadata["_last_tool_execution"]["proposed"] == 1
        assert session.metadata["_last_tool_execution"]["succeeded"] == 1
        assert session.metadata["_last_tool_execution"]["blocked"] == 0
    finally:
        await loop.aclose()


async def test_failed_session_save_does_not_start_continuation(tmp_path, monkeypatch) -> None:
    """首段存储失败时结束可见运行，续跑不会向模型发请求。"""
    provider = TurnScript([
        plan_response("start", "in_progress", "pending"),
        tool_response("inspect", "list_dir", {"path": "."}),
        plan_response("advance", "completed", "in_progress"),
        LLMResponse(content="这段不应执行。"),
    ])
    loop = AgentLoop(bus=MessageBus(), workspace=tmp_path, provider=provider, model="scripted", max_iterations=3)
    msg = InboundMessage(channel="cli", sender_id="user", chat_id="save-error", content="检查项目后报告。")

    async def fail_save(session):
        raise OSError("injected session save failure")

    monkeypatch.setattr(loop.sessions.state, "finish_turn", fail_save)
    try:
        await run_session(loop, msg)
        assert provider.tool_capable == [True, True, True]
    finally:
        await loop.aclose()


async def test_repeated_exec_reminds_once_and_keeps_changed_verification_output(tmp_path) -> None:
    """真实命令的非零退出可用于复现，重复回包压缩后仍可换方法并完成验证。"""
    fixture = tmp_path / "check.py"
    fixture.write_text("print('expected failure ' * 200)\nraise SystemExit(1)\n", encoding="utf-8")
    invoke = "& " if sys.platform == "win32" else ""
    command = {"command": f"{invoke}'{sys.executable}' check.py"}
    provider = TurnScript([
        plan_response("start", "in_progress", "pending"),
        *(tool_response(f"reproduce-{i}", "exec", command) for i in range(4)),
        plan_response("advance", "completed", "in_progress"),
        tool_response("repair", "write_file", {"path": "check.py", "content": "print('check passed')\n"}),
        tool_response("verify", "exec", command),
        plan_response("done", "completed", "completed", "completed"),
        LLMResponse(content="已修复并验证。"),
    ])
    loop = AgentLoop(bus=MessageBus(), workspace=tmp_path, provider=provider, model="scripted", max_iterations=6)
    msg = InboundMessage(channel="cli", sender_id="user", chat_id="repair", content="复现、修复并验证脚本。")
    try:
        await run_session(loop, msg)
        transcript = await loop.sessions.state.get(msg.session_key)
        observations = [row["content"] for row in transcript.messages if row.get("name") == "exec"]
        assert len(observations) == 5
        tool_outputs = [row["content"] for row in provider.prompts[5] if row.get("name") == "exec"]
        assert all("expected failure" in result and "Exit code: 1" in result for result in tool_outputs[:2])
        assert "same output and exit code three times" in observations[2]
        assert "same output and exit code three times" not in observations[3]
        assert len(observations[2]) < len(observations[1])
        assert len(observations[3]) < len(observations[2])
        assert "check passed" in observations[4] and "Exit code: 0" in observations[4]
        assert "Continue the same user request" in str(provider.prompts[6])
        assert transcript.messages[-1]["content"] == "已修复并验证。"
    finally:
        await loop.aclose()


async def test_natural_language_plan_is_restored_and_can_finish(tmp_path) -> None:
    key = "websocket:planning"
    workspace = tmp_path / "workspace"
    workspace.mkdir()

    def create_bot(*, resume: bool = False) -> tuple[Nanobot, SessionManager]:
        sessions = SessionManager(workspace, sessions_root=tmp_path / "sessions")
        loop = AgentLoop(bus=MessageBus(), workspace=workspace, provider=PlanningProvider(resume=resume),
                         model="scripted", session_manager=sessions)
        return Nanobot(loop), sessions

    bot, sessions = create_bot()
    try:
        result = await bot.run("复现日期解析的问题，修复后运行回归测试。", session_key=key)
        assert result.error is None
        state = await WebUISessionProjection(sessions).persisted_goal_state(key)
        assert state is not None and state["active"] is False
        assert state["plan"]["steps"][-1] == {"title": "运行回归测试", "status": "blocked"}
    finally:
        await bot.aclose()

    bot, sessions = create_bot(resume=True)
    try:
        result = await bot.run("继续之前的任务，完成回归测试。", session_key=key)
        assert result.error is None
        projection = WebUISessionProjection(sessions)
        state = await projection.persisted_goal_state(key)
        assert state is not None
        assert [step["status"] for step in state["plan"]["steps"]] == ["completed"] * 3
        await sessions.state.reset(key)
        assert await projection.persisted_goal_state(key) is None
    finally:
        await bot.aclose()
