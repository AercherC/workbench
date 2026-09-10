"""后台任务 worker。"""

from __future__ import annotations

from svc.runtime import retry_limit


def attempts_budget() -> int:
    """总尝试次数 = 首次执行 + 重试上限。

    BUG：忘记加首次执行那一次。
    """
    return retry_limit()


def run_with_retry(job) -> bool:
    for _ in range(attempts_budget()):
        if job():
            return True
    return False
