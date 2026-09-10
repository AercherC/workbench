"""示例测试：只校验键的格式，不校验生产 TTL 数值。"""

from service.runtime import build_key
from tests.fixtures.ttl import FIXTURE_TTL


def test_key_format():
    assert build_key("create_order", "r-1").startswith("idem:create_order:")


def test_fixture_constant_present():
    assert FIXTURE_TTL > 0
