"""下单服务（生产路径）。"""

from service.runtime import build_key, key_ttl_seconds


def create_order(order_id: str, request_id: str) -> dict:
    return {
        "order_id": order_id,
        "idempotency_key": build_key("create_order", request_id),
        "ttl_seconds": key_ttl_seconds(),
    }
