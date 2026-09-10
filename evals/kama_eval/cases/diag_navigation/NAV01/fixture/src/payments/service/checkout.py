"""支付下单。"""

from payments.client import http_client


def charge(order_id: str, amount_cents: int) -> dict:
    return http_client.send({"type": "charge", "order_id": order_id, "amount_cents": amount_cents})
