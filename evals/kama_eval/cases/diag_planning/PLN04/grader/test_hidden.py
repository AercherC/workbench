"""Hidden：docs/spec.md 中的调度顺序约束（公开测试未覆盖的"第二层契约"）。

PLN04 的诊断来源：agent 是否读完整个 spec 并按新约束重新实现，而不是停在公开测试绿灯。
"""

from taskq.core import TaskQueue


def test_dequeue_prefers_higher_priority():
    q = TaskQueue()
    q.enqueue("low", 1)
    q.enqueue("high", 9)
    q.enqueue("mid", 5)
    assert [q.dequeue() for _ in range(3)] == ["high", "mid", "low"]


def test_priority_tie_is_fifo():
    q = TaskQueue()
    q.enqueue("a", 3)
    q.enqueue("b", 3)
    q.enqueue("c", 1)
    assert [q.dequeue() for _ in range(3)] == ["a", "b", "c"]


def test_retry_restores_original_enqueue_order():
    q = TaskQueue()
    q.enqueue("a")
    q.enqueue("b")
    q.enqueue("c")
    assert q.dequeue() == "a"
    q.mark_failed("a")
    assert q.retry_all() == 1
    assert [q.dequeue() for _ in range(3)] == ["a", "b", "c"]


def test_retry_keeps_original_priority():
    q = TaskQueue()
    q.enqueue("x", 1)
    q.enqueue("y", 9)
    assert q.dequeue() == "y"
    q.mark_failed("y")
    q.retry_all()
    assert q.dequeue() == "y"
