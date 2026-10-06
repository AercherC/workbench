"""确定性调度服务。"""

from .model import Request


def enqueue(queue: list[Request], request: Request) -> list[Request]:
    return [*queue, request]
