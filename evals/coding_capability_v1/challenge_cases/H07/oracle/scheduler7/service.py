from .model import Task


def schedule(tasks: list[Task]) -> list[str]:
    by_id = {}
    positions = {}
    for position, task in enumerate(tasks):
        if task.id in by_id:
            raise ValueError("duplicate task id")
        by_id[task.id] = task
        positions[task.id] = position
    for task in tasks:
        if any(dependency not in by_id for dependency in task.depends_on):
            raise ValueError("missing dependency")
    completed = set()
    result = []
    while len(result) < len(tasks):
        ready = [
            task for task in tasks if task.id not in completed and set(task.depends_on) <= completed
        ]
        if not ready:
            raise ValueError("dependency cycle")
        chosen = min(ready, key=lambda task: (-task.priority, positions[task.id]))
        completed.add(chosen.id)
        result.append(chosen.id)
    return result
