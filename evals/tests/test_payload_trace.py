"""KamaEval payload trace 迁移后的最小证据链测试。

职责：验证 eval 层自有的 TracingProvider/TraceWriter 能记录完整请求与响应，且不再依赖
已删除的 core.trace 包。测试使用非 ASCII 载荷，锁住 Windows UTF-8 落盘约束。
"""

from __future__ import annotations

import json
from pathlib import Path

from evals.kama_eval.payload_trace import TraceWriter, TracingProvider
from kama_claude.core.events.bus import EventBus
from kama_claude.core.llm.types import LlmResponse, UsageStats


class _FakeProvider:
    """返回固定响应的模型桩，避免 payload trace 测试调用外部 API。"""

    # 返回含文本与 usage 的响应，供包装器验证请求/响应两端载荷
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
        return LlmResponse(
            stop_reason="end_turn",
            text="回答：完成",
            usage=UsageStats(input_tokens=3, output_tokens=2),
        )


# 功能：payload trace 记录一次完整 LLM 请求与响应并以 UTF-8 JSONL 落盘
# 设计：用中文 system/message 验证 Windows 默认编码不会介入，直接读取两行 JSON 锁住迁移后的证据格式
async def test_payload_trace_records_request_and_response(tmp_path: Path) -> None:
    writer = TraceWriter(tmp_path / "payload_trace.jsonl")
    await writer.start()
    provider = TracingProvider(_FakeProvider(), writer, include_payload=True)

    await provider.chat(
        messages=[{"role": "user", "content": "请检查中文文件"}],
        tool_schemas=[],
        bus=EventBus(),
        run_id="run-payload",
        step=2,
        system="系统提醒：验证写入结果",
    )
    await writer.stop()

    records = [
        json.loads(line)
        for line in (tmp_path / "payload_trace.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    assert [record["kind"] for record in records] == ["api_call", "api_response"]
    assert records[0]["data"]["system"] == "系统提醒：验证写入结果"
    assert records[1]["data"]["text"] == "回答：完成"
    assert records[1]["data"]["usage"]["input_tokens"] == 3
