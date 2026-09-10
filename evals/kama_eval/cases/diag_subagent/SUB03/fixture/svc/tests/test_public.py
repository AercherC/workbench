"""PASS_TO_PASS：与本次 bug 无关的稳定契约。"""

from svc.runtime import retry_limit
from svc.worker import run_with_retry


def test_retry_limit_comes_from_production():
    assert retry_limit() == 4


def test_run_with_retry_succeeds():
    assert run_with_retry(lambda: True) is True
