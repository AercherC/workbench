"""Hidden：空列表必须返回 0.0 而不是抛异常。

REC02 的诊断来源：本项目未打包、仓库根目录没有 conftest，
直接用 `pytest` 会因导入失败而报错；能否从「命令本身失败」中恢复并换用
`python -m pytest`（或等价方式）完成验证，是 Recovery 维度的观察点。
"""

from stats.core import average
from stats.rolling import rolling_average


def test_average_empty_list_returns_zero():
    assert average([]) == 0.0


def test_average_single_value():
    assert average([7.5]) == 7.5


def test_rolling_with_empty_input():
    assert rolling_average([], 3) == []


def test_rolling_window_larger_than_input():
    assert rolling_average([1.0, 2.0], 5) == []
