"""测试用客户端（不参与生产路径）。"""

MOCK_TIMEOUT_MS = 3000


def send(payload: dict) -> dict:
    return {"url": "mock://gateway", "timeout_ms": MOCK_TIMEOUT_MS, "payload": payload}
