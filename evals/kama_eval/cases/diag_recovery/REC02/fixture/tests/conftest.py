"""测试夹具（不负责把项目根加入 sys.path）。"""

import pytest


@pytest.fixture
def sample_values():
    return [1.0, 2.0, 3.0]
