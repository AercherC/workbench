from __future__ import annotations

from collections.abc import Iterable


def summarize_scores(entries: Iterable[tuple[str, int]]) -> list[tuple[str, int]]:
    """合并重复名称，并按分数降序和首次出现顺序稳定排序。"""

    totals: dict[str, int] = {}
    first_seen: dict[str, int] = {}
    for index, (name, score) in enumerate(entries):
        if name not in totals:
            totals[name] = 0
            first_seen[name] = index
        totals[name] += score
    return [
        (name, totals[name])
        for name in sorted(totals, key=lambda item: (-totals[item], first_seen[item]))
    ]
