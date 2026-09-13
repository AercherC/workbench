"""Run 级 token 汇总单元测试。

职责：验证 AgentRunner 把每次 `llm.usage` 累加到最终 `run.finished`，并保持
事件文件中的协议字段完整。测试不调用真实模型，只驱动共享 EventBus 与桩 provider。
"""

from __future__ import annotations

import json
from pathlib import Path

from kama_claude.core.bus.events import LlmUsageEvent
from kama_claude.core.config import KamaConfig
from kama_claude.core.events.bus import EventBus
from kama_claude.core.llm.types import LlmResponse
from kama_claude.core.runner import AgentRunner


class _UsageProvider:
    """发布固定用量事件并结束 run 的桩 provider。"""

    # 发布一次可核对的 LLM 用量事件，并返回无工具的成功响应
    async def chat(
        self,
        messages: list[dict[str, object]],
        tool_schemas: list[dict[str, object]],
        bus: EventBus,
        run_id: str,
        *,
        step: int = 0,
        system: str | None = None,
    ) -> LlmResponse:
        await bus.publish(
            LlmUsageEvent(
                run_id=run_id,
                input_tokens=11,
                output_tokens=7,
                cache_read_input_tokens=5,
                cache_creation_input_tokens=3,
                context_pct=0.25,
                ts="t",
            )
        )
        return LlmResponse(stop_reason="end_turn", text="done")


# 功能：run.finished 汇总一次 LLM 调用的四类 token 用量
# 设计：桩 provider 经真实 AgentRunner/EventWriter 链路发布 usage，直接读取协议落盘结果，覆盖汇总与持久化两层
async def test_run_finished_contains_accumulated_token_usage(tmp_path: Path) -> None:
    runner = AgentRunner(
        KamaConfig(),
        bus=EventBus(),
        provider=_UsageProvider(),
        runs_dir=tmp_path,
    )

    await runner.run_and_capture("goal", run_id="run-token")

    events = [
        json.loads(line)
        for line in (tmp_path / "run-token" / "events.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    finished = next(event for event in events if event["type"] == "run.finished")
    assert finished["input_tokens"] == 11
    assert finished["output_tokens"] == 7
    assert finished["cache_read_input_tokens"] == 5
    assert finished["cache_creation_input_tokens"] == 3
