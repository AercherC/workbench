"""从 JSON 结构读取报告配置。"""

from __future__ import annotations

from typing import Any

from .config import ReportConfig


# 将外部配置字典转换为带默认值的报告配置
def parse_config(payload: dict[str, Any]) -> ReportConfig:
    return ReportConfig(
        window=int(payload.get("window", 7)),
        include_empty=bool(payload.get("include_empty", False)),
    )
