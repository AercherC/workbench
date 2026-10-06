"""请求序列化边界。"""

from .model import Request


def from_payload(payload: dict) -> Request:
    priority = int(payload.get("priority", 0))
    if not 0 <= priority <= 9:
        raise ValueError("priority must be between 0 and 9")
    return Request(name=str(payload["name"]), priority=priority)


def to_payload(request: Request) -> dict:
    return {"name": request.name, "priority": request.priority}
