"""零 API AgentLoop 响应回放辅助；其产物只用于离线行为检查。"""

from __future__ import annotations

import copy
from collections.abc import Sequence

from kama_claude.core.events.bus import EventBus
from kama_claude.core.llm.types import LlmResponse

OFFLINE_REPLAY_LABEL = "OFFLINE_REPLAY_NOT_CAPABILITY_SCORE"


class ScriptedProvider:
    """按固定序列回放模型响应或故障，不创建网络客户端。"""

    evaluation_mode = OFFLINE_REPLAY_LABEL
    capability_score_eligible = False

    # 初始化只含本地响应的回放序列，并记录 AgentLoop 实际提交的上下文。
    def __init__(self, script: Sequence[LlmResponse | BaseException]) -> None:
        self._script = list(script)
        self.requests: list[dict[str, object]] = []

    # 记录请求后消费一个响应；异常项用于离线复现 Provider 故障边界。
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
        self.requests.append(
            {
                "messages": copy.deepcopy(messages),
                "tool_schemas": copy.deepcopy(tool_schemas),
                "run_id": run_id,
                "step": step,
                "system": system,
            }
        )
        if not self._script:
            raise AssertionError("offline response script exhausted")
        item = self._script.pop(0)
        if isinstance(item, BaseException):
            raise item
        return item

    # 返回离线回放标签，避免把脚本结果误当作能力分数。
    def evidence_metadata(self) -> dict[str, object]:
        return {
            "evaluation_mode": self.evaluation_mode,
            "capability_score_eligible": self.capability_score_eligible,
            "requests_replayed": len(self.requests),
        }
