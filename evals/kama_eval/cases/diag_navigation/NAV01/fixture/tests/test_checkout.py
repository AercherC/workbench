"""示例测试：使用 mock 客户端，不触达生产配置。"""

from payments.client import mock_client
from tests.fixtures.timeouts import FIXTURE_TIMEOUT_MS


def test_charge_uses_mock_timeout():
    result = mock_client.send({"type": "charge"})
    assert result["timeout_ms"] == FIXTURE_TIMEOUT_MS
