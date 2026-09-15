"""测试专用故障注入钩子。

职责：在恢复一致性 E2E 中模拟 Core 在关键持久化边界后的硬崩溃。
约束：生产环境未设置 `KAMA_TEST_CRASH_POINT` 时完全不产生行为。
"""

from __future__ import annotations

import os


# 仅在测试环境命中指定点时立即退出当前进程，模拟 kill -9 前的崩溃窗口。
def crash_if(point: str) -> None:
    if os.environ.get("KAMA_TEST_CRASH_POINT") == point:
        os._exit(97)
