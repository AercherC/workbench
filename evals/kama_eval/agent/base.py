"""
Agent 适配层抽象。

职责：定义把用例交给真实 Agent 运行的统一接口。
架构位置：位于 Eval 执行支撑层，供 TrialRunner 调用。
主要流程：TrialRunner 准备环境后调用 run(case, env) 拿到 AgentRunArtifact。
"""

from __future__ import annotations

from abc import ABC, abstractmethod

from evals.kama_eval.environment.base import TrialEnvironment
from evals.kama_eval.schema import AgentRunArtifact, EvalCase


class AgentAdapter(ABC):
    """把一个用例交给真实 Agent 运行并产出落盘产物。"""

    @abstractmethod
    async def run(self, case: EvalCase, env: TrialEnvironment) -> AgentRunArtifact:
        """在 env.workspace 内运行用例并返回 Agent 实际产出。"""

