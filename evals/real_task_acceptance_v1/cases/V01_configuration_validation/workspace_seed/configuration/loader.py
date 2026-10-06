from __future__ import annotations

from .model import Config


def parse_config(text: str) -> Config:
    """配置解析入口，留给 Agent 按 README 与任务契约完成。"""

    raise NotImplementedError("configuration parsing is not implemented")
