"""订单 API 入口。"""

from .service import build_order


def create_order(payload: dict[str, object]) -> dict[str, object]:
    """从外部 payload 创建一个可返回给调用方的订单。"""

    return build_order(payload)
