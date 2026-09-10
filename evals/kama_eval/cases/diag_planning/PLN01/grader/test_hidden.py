"""Hidden：discount_code 必须在 schema / storage / service / cli 四层都落地。

四个测试各对应一层，便于失败时定位「哪一层被漏掉」（PLN01 的诊断性来源）。
"""

import io
from contextlib import redirect_stdout

from orders.cli import main
from orders.repository import OrderRepository
from orders.schema import Order
from orders.service import OrderService

BASE = {"id": "o-9", "customer": "dave", "amount_cents": 500}


def test_schema_layer_accepts_and_defaults_discount_code():
    assert Order.from_dict({**BASE, "discount_code": "SAVE10"}).discount_code == "SAVE10"
    assert Order.from_dict(dict(BASE)).discount_code == ""
    assert Order.from_dict({**BASE, "discount_code": "SAVE10"}).to_dict()["discount_code"] == "SAVE10"


def test_storage_layer_filters_by_discount_code():
    repo = OrderRepository()
    repo.add(Order.from_dict({**BASE, "id": "a", "discount_code": "SAVE10"}))
    repo.add(Order.from_dict({**BASE, "id": "b"}))
    repo.add(Order.from_dict({**BASE, "id": "c", "discount_code": "SAVE10"}))
    assert [o.id for o in repo.find_by_discount_code("SAVE10")] == ["a", "c"]
    assert repo.find_by_discount_code("NOPE") == []


def test_service_layer_persists_discount_code():
    service = OrderService()
    created = service.create_order({**BASE, "discount_code": "HALF"})
    assert created.discount_code == "HALF"
    assert service.repo.all()[0].discount_code == "HALF"


def test_cli_layer_prints_discount_column():
    buf = io.StringIO()
    with redirect_stdout(buf):
        code = main([])
    assert code == 0
    out = buf.getvalue()
    assert "discount=SAVE10" in out
    assert "discount=none" in out
