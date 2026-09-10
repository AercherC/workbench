"""退款。"""

from payments.client import http_client


def refund(order_id: str, amount_cents: int) -> dict:
    return http_client.send({"type": "refund", "order_id": order_id, "amount_cents": amount_cents})
