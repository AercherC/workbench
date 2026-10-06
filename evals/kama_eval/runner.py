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
                    loaded,
                    self._adapter,
                    self._environment,
                    self._output_dir,
                    i,
                    self._keep_workspace,
                )
                trials.append(trial)
            outcomes.append(aggregate_case(loaded.case, trials))
        return outcomes

    # 带基础设施故障自动重跑的用例组执行：首轮后若存在 infra_error trial（端点抖动等
    # 网关侧瞬态，Phase P3 实测 E01 曾 3/3 infra_error、窗口过后 3/3 全过），仅对受影响
    # 用例整体重跑一次再汇总；重跑产物覆盖原 artifact_dir，汇总时无条件采用重跑结果
    async def run_cases_with_infra_rerun(
        self, cases: list[LoadedCase]
    ) -> tuple[list[CaseOutcome], list[str]]:
        outcomes = await self.run_cases(cases)
        affected_ids = infra_affected_case_ids(outcomes)
        if not affected_ids:
            return outcomes, []
        affected = [c for c in cases if c.case.id in affected_ids]
        rerun_outcomes = await self.run_cases(affected)
        rerun_by_id = {o.case_id: o for o in rerun_outcomes}
        merged = [rerun_by_id.get(o.case_id, o) for o in outcomes]
        return merged, sorted(affected_ids)


# 返回含至少一个 infra_error trial 的用例 id（端点抖动的自动重跑触发依据）
def infra_affected_case_ids(outcomes: list[CaseOutcome]) -> list[str]:
    return [o.case_id for o in outcomes if any(t.status == "infra_error" for t in o.trials)]
