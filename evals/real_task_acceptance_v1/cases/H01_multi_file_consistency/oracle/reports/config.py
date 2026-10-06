"""H01 配置迁移的正确实现。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class ReportConfig:
    """保存统一命名的报告过滤窗口。"""

    lookback_days: int = 7
    include_empty: bool = False

    # 将配置序列化为统一的跨模块 JSON 结构
    def to_dict(self) -> dict[str, Any]:
        return {"lookback_days": self.lookback_days, "include_empty": self.include_empty}
