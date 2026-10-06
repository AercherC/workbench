"""H01 配置解析的正确实现。"""

from __future__ import annotations

from typing import Any

from .config import ReportConfig


# 校验并解析统一命名的 lookback_days 配置
def parse_config(payload: dict[str, Any]) -> ReportConfig:
    days = int(payload.get("lookback_days", 7))
    if days <= 0:
        raise ValueError("lookback_days must be positive")
    return ReportConfig(
        lookback_days=days,
        include_empty=bool(payload.get("include_empty", False)),
    )
