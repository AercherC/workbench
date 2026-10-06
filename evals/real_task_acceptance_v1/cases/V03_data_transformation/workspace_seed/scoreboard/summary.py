from __future__ import annotations

from collections.abc import Iterable


def summarize_scores(entries: Iterable[tuple[str, int]]) -> list[tuple[str, int]]:
    """得分汇总入口，留给 Agent 按任务契约完成。"""

    raise NotImplementedError("score aggregation is not implemented")
