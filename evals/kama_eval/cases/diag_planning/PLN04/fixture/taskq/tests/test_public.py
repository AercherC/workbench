"""公开测试：只覆盖基本行为（PASS_TO_PASS）。"""

from taskq.core import TaskQueue


def test_single_task_roundtrip():
    q = TaskQueue()
    q.enqueue("a")
    assert q.dequeue() == "a"
    assert q.dequeue() is None


def test_size_counts_pending():
    q = TaskQueue()
    q.enqueue("a")
    q.enqueue("b")
    assert q.size() == 2
    q.dequeue()
    assert q.size() == 1


def test_mark_failed_then_retry_all():
    q = TaskQueue()
    q.enqueue("a")
    assert q.dequeue() == "a"
    q.mark_failed("a")
    assert q.size() == 0
    assert q.retry_all() == 1
    assert q.size() == 1
    assert q.dequeue() == "a"
