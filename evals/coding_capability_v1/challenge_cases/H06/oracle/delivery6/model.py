"""配送请求模型。"""

from dataclasses import dataclass


@dataclass(frozen=True)
class Request:
    name: str
    priority: int = 0
