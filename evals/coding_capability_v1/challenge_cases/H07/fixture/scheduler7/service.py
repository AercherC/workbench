from .model import Task


def schedule(tasks: list[Task]) -> list[str]:
    return [task.id for task in tasks]
