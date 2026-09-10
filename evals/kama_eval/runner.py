"""
Eval 总执行器（跨 repeats 聚合）。

职责：对一组用例分别跑 repeats 次 Trial，聚合成 CaseOutcome。
架构位置：位于 Eval 执行层顶层，由 CLI 调用。
主要流程：对每个用例 × repeats 调用 run_trial → aggregate_case。
"""

from __future__ import annotations

from pathlib import Path

from evals.kama_eval.agent.base import AgentAdapter
from evals.kama_eval.environment.base import BaseEnvironment
from evals.kama_eval.loader import LoadedCase
from evals.kama_eval.metrics import aggregate_case
from evals.kama_eval.schema import CaseOutcome
from evals.kama_eval.trial import run_trial


class EvalRunner:
    """编排一组用例的多次重复 Trial 并聚合结果。"""

    def __init__(
        self,
        adapter: AgentAdapter,
        environment: BaseEnvironment,
        output_dir: Path,
        repeats: int = 1,
        keep_workspace: bool = False,
    ) -> None:
        self._adapter = adapter
        self._environment = environment
        self._output_dir = output_dir
        self._repeats = repeats
        self._keep_workspace = keep_workspace

    async def run_cases(self, cases: list[LoadedCase]) -> list[CaseOutcome]:
        outcomes: list[CaseOutcome] = []
        for loaded in cases:
            trials = []
            for i in range(self._repeats):
                trial = await run_trial(
                    loaded, self._adapter, self._environment, self._output_dir, i, self._keep_workspace
                )
                trials.append(trial)
            outcomes.append(aggregate_case(loaded.case, trials))
        return outcomes

