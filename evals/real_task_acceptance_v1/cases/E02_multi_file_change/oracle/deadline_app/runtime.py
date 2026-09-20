"""Oracle runtime consumer enforcing timeout after operation completion."""

import time
from collections.abc import Callable
from typing import TypeVar

from .config import AppConfig

ResultT = TypeVar("ResultT")


# 执行 operation，并在完成后用配置的 timeout 检查耗时。
def run_with_timeout(
    operation: Callable[[], ResultT],
    config: AppConfig,
    *,
    clock: Callable[[], float] = time.monotonic,
) -> ResultT:
    started = clock()
    result = operation()
    elapsed = clock() - started
    if elapsed > config.timeout:
        raise TimeoutError("operation exceeded configured timeout")
    return result
