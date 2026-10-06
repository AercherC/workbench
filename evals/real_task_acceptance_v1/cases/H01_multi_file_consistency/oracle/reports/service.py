"""H01 报告服务的正确实现。"""

from __future__ import annotations

from typing import Any

from .config import ReportConfig


# 用统一配置字段筛选报告记录
def build_report(records: list[dict[str, Any]], config: ReportConfig) -> dict[str, Any]:
    selected = [
        record
        for record in records
        if int(record["age_days"]) <= config.lookback_days
    ]
    if not selected and not config.include_empty:
        return {"count": 0, "names": []}
    return {"count": len(selected), "names": [str(record["name"]) for record in selected]}
