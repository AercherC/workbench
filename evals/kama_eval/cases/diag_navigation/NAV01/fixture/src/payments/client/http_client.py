"""外部 HTTP 请求客户端（生产路径）。"""

from payments.config.settings import GATEWAY_URL, MAX_RETRIES, REQUEST_TIMEOUT_MS


def send(payload: dict, url: str = GATEWAY_URL, timeout_ms: int = REQUEST_TIMEOUT_MS) -> dict:
    """发起一次外部请求。

    超时时间取自生产配置 settings.REQUEST_TIMEOUT_MS。
    """
    return {"url": url, "timeout_ms": timeout_ms, "retries": MAX_RETRIES, "payload": payload}
