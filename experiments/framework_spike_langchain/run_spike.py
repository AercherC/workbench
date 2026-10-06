"""LangChain/LangGraph 离线适配试验；所有模型输出均来自本地脚本。"""

from __future__ import annotations

import asyncio
import json
import sqlite3
import tempfile
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from langchain.agents import create_agent
from langchain.agents.middleware import HumanInTheLoopMiddleware
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.tools import tool
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.types import Command


class SimulatedProcessCrash(BaseException):
    """模拟工具副作用已发生、图节点结果尚未检查点化时的进程崩溃。"""


class ScriptedOfflineModel(BaseChatModel):
    """按预设消息响应的假聊天模型，不读取密钥，也不发起网络请求。"""

    responses: list[AIMessage]

    # 接受 create_agent 绑定工具的调用约定；脚本化响应已包含工具调用内容。
    def bind_tools(
        self,
        tools: Sequence[Any],
        *,
        tool_choice: str | None = None,
        **kwargs: Any,
    ) -> ScriptedOfflineModel:
        return self

    # 消费下一条固定响应，耗尽时明确失败以免把缺失模型轮次误判为成功。
    def _generate(
        self,
        messages: list[Any],
        stop: list[str] | None = None,
        run_manager: Any = None,
        **kwargs: Any,
    ) -> ChatResult:
        if not self.responses:
            raise AssertionError("假模型响应队列已耗尽")
        return ChatResult(generations=[ChatGeneration(message=self.responses.pop(0))])

    @property
    def _llm_type(self) -> str:
        return "scripted-offline-model"


# 创建仅在临时实验目录追加文本的工具，可选在副作用后模拟中断。
def _write_tool(
    output_path: Path,
    *,
    crash_after_first_write: bool = False,
) -> tuple[Any, list[int]]:
    attempts = [0]

    @tool("write_scratchpad")
    def write_scratchpad(content: str) -> str:
        """向隔离的临时文件追加内容，供实验观察真实工具副作用。"""
        attempts[0] += 1
        output_path.parent.mkdir(parents=True, exist_ok=True)
        with output_path.open("a", encoding="utf-8") as stream:
            stream.write(content + "\n")
        if crash_after_first_write and attempts[0] == 1:
            raise SimulatedProcessCrash("副作用已写入，工具结果尚未返回")
        return f"written:{content}"

    return write_scratchpad, attempts


# 构造同一写工具的 HITL 审批策略；没有审批决策时工具不会运行。
def _create_agent(
    model: ScriptedOfflineModel,
    write_tool: Any,
    checkpointer: Any,
    *,
    require_approval: bool,
) -> Any:
    middleware = (
        [
            HumanInTheLoopMiddleware(
                interrupt_on={
                    "write_scratchpad": {
                        "allowed_decisions": ["approve", "reject"]
                    }
                }
            )
        ]
        if require_approval
        else []
    )
    return create_agent(
        model=model,
        tools=[write_tool],
        middleware=middleware,
        checkpointer=checkpointer,
    )


# 将 LangChain 的总输入量与缓存分项映射为 KamaClaude 的未缓存/缓存字段。
def _map_usage(messages: Sequence[Any], run_id: str, context_window: int) -> list[dict[str, Any]]:
    mapped: list[dict[str, Any]] = []
    for message in messages:
        if not isinstance(message, AIMessage) or not message.usage_metadata:
            continue
        usage = message.usage_metadata
        details = usage.get("input_token_details", {})
        cache_read = int(details.get("cache_read", 0))
        cache_creation = int(details.get("cache_creation", 0))
        full_input = int(usage["input_tokens"])
        if cache_read + cache_creation > full_input:
            raise AssertionError("缓存分项大于 LangChain 总输入量")
        mapped.append(
            {
                "type": "llm.usage",
                "run_id": run_id,
                # KamaClaude 的 input_tokens 不含单列缓存分项。
                "input_tokens": full_input - cache_read - cache_creation,
                "output_tokens": int(usage["output_tokens"]),
                "cache_read_input_tokens": cache_read,
                "cache_creation_input_tokens": cache_creation,
                # 按目标模型已知上下文窗口计算；框架通用事件不会替应用提供此值。
                "context_pct": full_input / context_window,
                "ts": datetime.now(UTC).isoformat(),
            }
        )
    return mapped


# 验证 create_agent 的模型调用、工具回填、结束顺序、usage 与运行事件流。
def _scenario_normal_cycle(root: Path) -> dict[str, Any]:
    run_id = "spike-normal-run"
    output_path = root / "normal" / "scratchpad.txt"
    write_tool, attempts = _write_tool(output_path)
    model = ScriptedOfflineModel(
        responses=[
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": "write_scratchpad",
                        "args": {"content": "cycle-ok"},
                        "id": "call-cycle-1",
                        "type": "tool_call",
                    }
                ],
                usage_metadata={
                    "input_tokens": 14,
                    "output_tokens": 4,
                    "total_tokens": 18,
                    "input_token_details": {"cache_read": 3, "cache_creation": 1},
                },
            ),
            AIMessage(
                content="写入完成。",
                usage_metadata={
                    "input_tokens": 9,
                    "output_tokens": 3,
                    "total_tokens": 12,
                    "input_token_details": {"cache_read": 0, "cache_creation": 0},
                },
            ),
        ]
    )
    agent = _create_agent(model, write_tool, InMemorySaver(), require_approval=False)
    config = {
        "configurable": {"thread_id": run_id},
        "metadata": {"run_id": run_id},
    }

    async def collect_events() -> list[dict[str, Any]]:
        events: list[dict[str, Any]] = []
        async for event in agent.astream_events(
            {"messages": [HumanMessage(content="写入测试内容")]},
            config,
            version="v2",
        ):
            events.append(event)
        return events

    events = asyncio.run(collect_events())
    messages = agent.get_state(config).values["messages"]
    assert len(messages) == 4
    assert isinstance(messages[0], HumanMessage)
    assert isinstance(messages[1], AIMessage) and messages[1].tool_calls[0]["id"] == "call-cycle-1"
    assert isinstance(messages[2], ToolMessage) and messages[2].tool_call_id == "call-cycle-1"
    assert messages[2].content == "written:cycle-ok"
    assert isinstance(messages[3], AIMessage) and messages[3].content == "写入完成。"
    assert attempts[0] == 1
    assert output_path.read_text(encoding="utf-8").splitlines() == ["cycle-ok"]

    tracked_names = {
        "on_chat_model_start",
        "on_chat_model_end",
        "on_tool_start",
        "on_tool_end",
    }
    event_order = [event["event"] for event in events if event["event"] in tracked_names]
    assert event_order == [
        "on_chat_model_start",
        "on_chat_model_end",
        "on_tool_start",
        "on_tool_end",
        "on_chat_model_start",
        "on_chat_model_end",
    ]
    assert all(event.get("metadata", {}).get("run_id") == run_id for event in events)

    mapped_usage = _map_usage(messages, run_id, context_window=1000)
    totals = {
        key: sum(event[key] for event in mapped_usage)
        for key in (
            "input_tokens",
            "output_tokens",
            "cache_read_input_tokens",
            "cache_creation_input_tokens",
        )
    }
    assert totals == {
        "input_tokens": 19,
        "output_tokens": 7,
        "cache_read_input_tokens": 3,
        "cache_creation_input_tokens": 1,
    }
    return {
        "status": "PASS",
        "message_order": [type(message).__name__ for message in messages],
        "event_order": event_order,
        "mapped_run_usage_totals": totals,
        "tool_effect_count": attempts[0],
    }


# 验证 HITL 的拒绝结果会跳过写工具，并将拒绝原因回填模型历史。
def _scenario_rejection(root: Path) -> dict[str, Any]:
    output_path = root / "rejection" / "scratchpad.txt"
    write_tool, attempts = _write_tool(output_path)
    model = ScriptedOfflineModel(
        responses=[
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": "write_scratchpad",
                        "args": {"content": "must-not-write"},
                        "id": "call-reject-1",
                        "type": "tool_call",
                    }
                ],
            ),
            AIMessage(content="已按拒绝处理。"),
        ]
    )
    agent = _create_agent(model, write_tool, InMemorySaver(), require_approval=True)
    config = {"configurable": {"thread_id": "spike-reject-run"}}
    interrupted = agent.invoke(
        {"messages": [HumanMessage(content="写入受保护内容")]}, config
    )
    assert interrupted.get("__interrupt__")
    assert not output_path.exists() and attempts[0] == 0

    result = agent.invoke(
        Command(
            resume={
                "decisions": [
                    {"type": "reject", "message": "实验拒绝；不要重试写操作。"}
                ]
            }
        ),
        config,
    )
    final_messages = result["messages"]
    rejection_message = next(
        message
        for message in final_messages
        if isinstance(message, ToolMessage) and message.tool_call_id == "call-reject-1"
    )
    assert rejection_message.status == "error"
    assert "rejected" in str(rejection_message.content).lower()
    assert attempts[0] == 0 and not output_path.exists()
    return {"status": "PASS", "write_attempts": attempts[0], "tool_result_status": rejection_message.status}


# 验证人工审批前的 SQLite checkpoint 能在重建图实例后恢复且只写一次。
def _scenario_prewrite_restart(root: Path) -> dict[str, Any]:
    database = root / "prewrite" / "checkpoints.sqlite"
    output_path = root / "prewrite" / "scratchpad.txt"
    database.parent.mkdir(parents=True, exist_ok=True)
    write_tool, attempts = _write_tool(output_path)
    thread_config = {"configurable": {"thread_id": "spike-prewrite-restart"}}

    connection = sqlite3.connect(database, check_same_thread=False)
    checkpointer = SqliteSaver(connection)
    checkpointer.setup()
    first_agent = _create_agent(
        ScriptedOfflineModel(
            responses=[
                AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "name": "write_scratchpad",
                            "args": {"content": "resume-once"},
                            "id": "call-resume-1",
                            "type": "tool_call",
                        }
                    ],
                )
            ]
        ),
        write_tool,
        checkpointer,
        require_approval=True,
    )
    try:
        paused = first_agent.invoke(
            {"messages": [HumanMessage(content="写入后等待审批")]}, thread_config
        )
        assert paused.get("__interrupt__")
        assert attempts[0] == 0 and not output_path.exists()
    finally:
        connection.close()
    del first_agent, checkpointer

    reopened_connection = sqlite3.connect(database, check_same_thread=False)
    reopened_checkpointer = SqliteSaver(reopened_connection)
    reopened_checkpointer.setup()
    resumed_agent = _create_agent(
        ScriptedOfflineModel(responses=[AIMessage(content="恢复后完成。")]),
        write_tool,
        reopened_checkpointer,
        require_approval=True,
    )
    try:
        result = resumed_agent.invoke(
            Command(resume={"decisions": [{"type": "approve"}]}), thread_config
        )
        assert result["messages"][-1].content == "恢复后完成。"
        assert attempts[0] == 1
        assert output_path.read_text(encoding="utf-8").splitlines() == ["resume-once"]
    finally:
        reopened_connection.close()
    return {
        "status": "PASS",
        "checkpoint_backend": "SQLite file; closed and reopened between pause and resume",
        "side_effect_count": attempts[0],
    }


# 复现工具已写入但图节点未提交结果时恢复会重放副作用的边界。
def _scenario_midtool_crash(root: Path) -> dict[str, Any]:
    database = root / "midtool-crash" / "checkpoints.sqlite"
    output_path = root / "midtool-crash" / "effects.txt"
    database.parent.mkdir(parents=True, exist_ok=True)
    write_tool, attempts = _write_tool(output_path, crash_after_first_write=True)
    thread_config = {"configurable": {"thread_id": "spike-midtool-crash"}}
    connection = sqlite3.connect(database, check_same_thread=False)
    checkpointer = SqliteSaver(connection)
    checkpointer.setup()
    first_agent = _create_agent(
        ScriptedOfflineModel(
            responses=[
                AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "name": "write_scratchpad",
                            "args": {"content": "ambiguous-effect"},
                            "id": "call-crash-1",
                            "type": "tool_call",
                        }
                    ],
                )
            ]
        ),
        write_tool,
        checkpointer,
        require_approval=False,
    )
    try:
        try:
            first_agent.invoke(
                {"messages": [HumanMessage(content="执行写操作")]}, thread_config
            )
        except SimulatedProcessCrash:
            pass
        else:
            raise AssertionError("工具副作用后的模拟进程中断没有发生")
        assert output_path.read_text(encoding="utf-8").splitlines() == ["ambiguous-effect"]
        assert first_agent.get_state(thread_config).next == ("tools",)
    finally:
        connection.close()
    del first_agent, checkpointer

    reopened_connection = sqlite3.connect(database, check_same_thread=False)
    reopened_checkpointer = SqliteSaver(reopened_connection)
    reopened_checkpointer.setup()
    resumed_agent = _create_agent(
        ScriptedOfflineModel(responses=[AIMessage(content="恢复循环结束。")]),
        write_tool,
        reopened_checkpointer,
        require_approval=False,
    )
    try:
        resumed_agent.invoke(None, thread_config)
        effects = output_path.read_text(encoding="utf-8").splitlines()
        assert effects == ["ambiguous-effect", "ambiguous-effect"]
    finally:
        reopened_connection.close()
    return {
        "status": "NOT_EQUIVALENT",
        "recovery_point": "after-side-effect/before-tools-node-checkpoint",
        "side_effect_count_after_resume": len(effects),
        "evidence": "LangGraph replayed the tools node and appended a second write.",
    }


# 运行四项离线场景并输出可复现的结构化结果。
def main() -> None:
    experiment_dir = Path(__file__).resolve().parent
    with tempfile.TemporaryDirectory(prefix="run-", dir=experiment_dir) as temp_dir:
        root = Path(temp_dir)
        results = {
            "normal_cycle": _scenario_normal_cycle(root),
            "permission_rejection": _scenario_rejection(root),
            "prewrite_checkpoint_resume": _scenario_prewrite_restart(root),
            "midtool_crash_boundary": _scenario_midtool_crash(root),
        }
    print(json.dumps(results, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
