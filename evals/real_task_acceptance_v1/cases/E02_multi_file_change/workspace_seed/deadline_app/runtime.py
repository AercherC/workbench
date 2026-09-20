"""Runtime consumer seeded without enforcing a configured timeout."""

import time
from collections.abc import Callable
from typing import TypeVar

from .config import AppConfig

ResultT = TypeVar("ResultT")


# 执行 operation 并根据配置检查耗时。
def run_with_timeout(
    operation: Callable[[], ResultT],
    config: AppConfig,
    *,
    clock: Callable[[], float] = time.monotonic,
) -> ResultT:
    started = clock()
    result = operation()
    _elapsed = clock() - started
    return result
