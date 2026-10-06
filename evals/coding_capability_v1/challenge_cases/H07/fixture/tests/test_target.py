from scheduler7.model import Task
from scheduler7.service import schedule


def test_dependency_and_priority_order():
    tasks = [Task("build", ("fetch",), 9), Task("docs", (), 1), Task("fetch", (), 3)]
    assert schedule(tasks) == ["fetch", "build", "docs"]
