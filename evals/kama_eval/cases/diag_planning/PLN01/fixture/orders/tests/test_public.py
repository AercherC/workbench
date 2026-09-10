"""PASS_TO_PASS：新增字段前后都必须保持的既有契约。"""

import pytest

from orders.cli import build_service
from orders.repository import OrderRepository
from orders.schema import Order
from orders.service import OrderService


def test_from_dict_requires_core_fields():
    with pytest.raises(ValueError):
        Order.from_dict({"id": "x", "customer": "y"})


def test_from_dict_builds_order():
    order = Order.from_dict({"id": "o-1", "customer": "alice", "amount_cents": 100})
    assert (order.id, order.customer, order.amount_cents) == ("o-1", "alice", 100)


def test_repository_add_and_query():
    repo = OrderRepository()
    repo.add(Order(id="o-1", customer="alice", amount_cents=100))
    repo.add(Order(id="o-2", customer="bob", amount_cents=250))
    assert len(repo.all()) == 2
    assert [o.id for o in repo.find_by_customer("bob")] == ["o-2"]
    assert repo.get("o-1") is not None
    assert repo.get("nope") is None


def test_service_total_cents():
    service = OrderService()
    service.create_order({"id": "o-1", "customer": "alice", "amount_cents": 100})
    service.create_order({"id": "o-2", "customer": "bob", "amount_cents": 250})
    assert service.total_cents() == 350


def test_cli_service_has_sample_orders():
    service = build_service()
    assert len(service.repo.all()) == 3
    assert service.total_cents() == 2599 + 1490 + 8800
