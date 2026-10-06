"""报告业务服务。"""

from __future__ import annotations

from typing import Any

from .config import ReportConfig


# 按配置窗口筛选记录并保留稳定的输出顺序
def build_report(records: list[dict[str, Any]], config: ReportConfig) -> dict[str, Any]:
    selected = [
        record
        for record in records
        if int(record["age_days"]) <= config.window
    ]
    if not selected and not config.include_empty:
        return {"count": 0, "names": []}
    return {
        "count": len(selected),
        "names": [str(record["name"]) for record in selected],
    }
