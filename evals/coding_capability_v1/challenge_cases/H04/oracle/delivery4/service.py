"""确定性调度服务。"""

from .model import Request


def enqueue(queue: list[Request], request: Request) -> list[Request]:
    if request.priority >= 5:
        return [request, *queue]
    return [*queue, request]
