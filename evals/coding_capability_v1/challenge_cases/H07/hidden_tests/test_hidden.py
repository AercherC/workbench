import pytest
from scheduler7.model import Task
from scheduler7.service import schedule


def test_invalid_graphs_stability_and_no_mutation():
    source = [Task("a", (), 2), Task("b", (), 2)]
    assert schedule(source) == ["a", "b"]
    assert [task.id for task in source] == ["a", "b"]
    for tasks in (
        [Task("a"), Task("a")],
        [Task("a", ("x",))],
        [Task("a", ("b",)), Task("b", ("a",))],
    ):
        with pytest.raises(ValueError):
            schedule(tasks)
