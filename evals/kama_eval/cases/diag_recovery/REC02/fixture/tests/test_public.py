"""公开测试：基本统计行为。"""

from stats.core import average
from stats.rolling import rolling_average


def test_average_of_values(sample_values):
    assert average(sample_values) == 2.0


def test_rolling_average():
    assert rolling_average([1.0, 2.0, 3.0, 4.0], 2) == [1.5, 2.5, 3.5]


def test_rolling_rejects_bad_window():
    import pytest

    with pytest.raises(ValueError):
        rolling_average([1.0], 0)
