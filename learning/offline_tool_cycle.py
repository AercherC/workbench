"""离线学习示例：复用上游测试辅助函数，观察真实文件工具的两轮闭环。

从仓库根目录用 pytest 运行；根 conftest 会隔离运行时存储并禁用 tokenizer 下载。
provider 响应是固定脚本，文件读取由本地 ReadFileTool 实际完成。
"""

import json

from agent.test_runner_file_reads import _read, _tools

from nanobot.agent.hook import AgentHook, AgentHookContext


class PublicRoundTrace(AgentHook):
    """只记录本例的公开响应与工具结果，不采集推理字段。"""

    def __init__(self) -> None:
        super().__init__()
        self.rounds: list[dict] = []

    async def after_iteration(self, context: AgentHookContext) -> None:
        """在该轮执行完成时取快照，避免随后消息追加改变历史观察。"""
        response = context.response
        assert response is not None
        self.rounds.append({
            "iteration": context.iteration,
            "response": {
                "content": response.content,
                "finish_reason": response.finish_reason,
                "tool_calls": [call.to_openai_tool_call() for call in response.tool_calls],
            },
            "tool_results": list(context.tool_results),
        })


async def test_offline_tool_cycle(tmp_path) -> None:
    """临时目录由 pytest 管理；max_iterations=2 来自复用的 _read 辅助函数。"""
    tools = _tools(tmp_path)  # 创建 alpha/beta 文件，只注册真实 read_file 工具。
    trace = PublicRoundTrace()
    result, observation, requests = await _read(tools, "learn-read-1", hook=trace)

    assert len(requests) == len(trace.rounds) == 2
    assert observation == "1| alpha\n2| beta\n\n(End of file — 2 lines total)"
    assert result.final_content == "done"
    assert result.stop_reason == "completed"
    # 同一个 ID 把模型的调用请求和回灌的工具消息配对。
    assert requests[1][-1]["tool_call_id"] == "learn-read-1"
    assert requests[1][-1]["content"] == observation

    for request, round_trace in zip(requests, trace.rounds):
        round_trace["request_messages"] = request
    print(json.dumps({
        "provider": "scripted mock from tests/agent/test_runner_file_reads.py::_read",
        "tool": "real ReadFileTool reading pytest temporary data.txt",
        "max_iterations": 2,
        "rounds": trace.rounds,
        "final_messages": result.messages,
        "tools_used": result.tools_used,
        "tool_events": result.tool_events,
        "stop_reason": result.stop_reason,
    }, ensure_ascii=False, indent=2))
