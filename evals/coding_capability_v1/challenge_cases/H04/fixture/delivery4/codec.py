"""请求序列化边界。"""

from .model import Request


def from_payload(payload: dict) -> Request:
    return Request(name=str(payload["name"]))


def to_payload(request: Request) -> dict:
    return {"name": request.name}
