"""仅测试使用的确定性 Provider。

职责：为真实 daemon 恢复 E2E 提供不依赖外部 API 的固定模型响应。
约束：只有显式设置 `KAMA_TEST_LLM=recovery` 时才由工厂加载，生产默认路径不触发。
"""

from __future__ import annotations

from kama_claude.core.events.bus import EventBus
from kama_claude.core.llm.types import LlmResponse, ToolCallBlock


class RecoveryTestProvider:
    """首次请求创建一个写文件 tool_use，恢复后的请求返回 end_turn。"""

    # 按上下文判断是否已经产生 tool_use；同一 run 重启时保持相同 ID，不同 run 隔离 history。
    @staticmethod
    def _has_tool_use(messages: list[dict[str, object]]) -> bool:
        for message in messages:
            content = message.get("content")
            if not isinstance(content, list):
                continue
            if any(
                isinstance(block, dict) and block.get("type") == "tool_use"
                for block in content
            ):
                return True
        return False

    # 返回固定工具请求或结束响应，供跨 daemon 恢复测试验证原 run 继续。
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
        if self._has_tool_use(messages):
            return LlmResponse(stop_reason="end_turn", text="recovered")
        return LlmResponse(
            stop_reason="tool_use",
            tool_calls=[
                ToolCallBlock(
                    id=f"recovery-tool-use-{run_id}",
                    name="write_file",
                    input={"path": "recovery-marker.txt", "content": "executed"},
                )
            ],
        )
