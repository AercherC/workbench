"""报告配置模型。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class ReportConfig:
    """保存报告过滤窗口和空结果策略。"""

    window: int = 7
    include_empty: bool = False

    # 将配置序列化为 CLI 和调用方共用的 JSON 结构
    def to_dict(self) -> dict[str, Any]:
        return {"window": self.window, "include_empty": self.include_empty}
