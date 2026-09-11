"""
计划领域模型（Planning State）。

职责：定义任务、计划的可序列化结构，以及状态机、依赖就绪与环检测等纯规则。
架构位置：位于 Agent 扩展编排层，为 PlanManager 提供无副作用的状态定义与校验规则。
主要流程：工具输入经 TaskSpec 描述计划，PlanState/Task 负责序列化；迁移合法性由
ALLOWED_TRANSITIONS 统一约束（completed 为终态）。

设计要点：
- depends_on 永久保留，"是否可开始"由 is_ready 动态计算，不物理删除依赖关系；
- 状态机取最小约束：唯一禁令是离开 completed（返工走 task_plan 全量重规划）；
- from_dict 兼容旧版 task_N.json 的 blocked_by 字段名。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

TaskStatus = Literal["pending", "in_progress", "completed"]
PlanStatus = Literal["active", "completed"]

# 合法状态迁移表：completed 是终态，其余迁移（含 pending→completed、in_progress→pending）放行
ALLOWED_TRANSITIONS: dict[TaskStatus, frozenset[TaskStatus]] = {
    "pending": frozenset({"in_progress", "completed"}),
    "in_progress": frozenset({"pending", "completed"}),
    "completed": frozenset(),
}

# 渲染进 system prompt 的非完成任务数上限，防止计划膨胀拖垮每步 token 成本
MAX_RENDER_TASKS = 20


# 校验状态迁移合法性；非法迁移抛 ValueError
def validate_transition(old: TaskStatus, new: TaskStatus) -> None:
    """校验一次任务状态迁移是否合法，completed 为终态。"""
    if old == new:
        return
    if new not in ALLOWED_TRANSITIONS[old]:
        raise ValueError(
            f"invalid status transition: {old} -> {new} "
            "(completed is terminal; rework by calling task_plan to replace the plan)"
        )


@dataclass
class TaskSpec:
    """task_plan 工具输入中的一个任务描述（不含 id 与状态，由运行时分配）。"""

    subject: str
    description: str = ""
    depends_on: list[int] = field(default_factory=list)
    completion_criteria: str = ""


@dataclass
class Task:
    """描述计划任务的内容、状态、依赖与生命周期时间戳。"""

    id: int
    subject: str
    description: str = ""
    status: TaskStatus = "pending"
    depends_on: list[int] = field(default_factory=list)
    completion_criteria: str = ""
    result: str = ""
    created_at: str = ""
    started_at: str = ""
    completed_at: str = ""
    updated_at: str = ""

    # 序列化为 dict，字段名与 plan.json 格式一致
    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "subject": self.subject,
            "description": self.description,
            "status": self.status,
            "depends_on": self.depends_on,
            "completion_criteria": self.completion_criteria,
            "result": self.result,
            "created_at": self.created_at,
            "started_at": self.started_at,
            "completed_at": self.completed_at,
            "updated_at": self.updated_at,
        }

    # 从 dict 构造 Task；缺失字段取默认值，兼容旧版 blocked_by 字段名
    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Task:
        deps = data.get("depends_on", data.get("blocked_by", []))
        return cls(
            id=int(data["id"]),
            subject=str(data.get("subject", "")),
            description=str(data.get("description", "")),
            status=data.get("status", "pending"),
            depends_on=[int(x) for x in deps],
            completion_criteria=str(data.get("completion_criteria", "")),
            result=str(data.get("result", "")),
            created_at=str(data.get("created_at", "")),
            started_at=str(data.get("started_at", "")),
            completed_at=str(data.get("completed_at", "")),
            updated_at=str(data.get("updated_at", "")),
        )


@dataclass
class PlanState:
    """一次 run 的整体计划状态：版本、生命周期、当前任务与任务集合。"""

    version: int = 1
    status: PlanStatus = "active"
    current_task_id: int | None = None
    tasks: list[Task] = field(default_factory=list)
    created_at: str = ""
    updated_at: str = ""

    # 序列化为 dict，字段名与 plan.json 格式一致
    def to_dict(self) -> dict[str, Any]:
        return {
            "version": self.version,
            "status": self.status,
            "current_task_id": self.current_task_id,
            "tasks": [t.to_dict() for t in self.tasks],
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }

    # 从 dict 构造 PlanState；缺失字段取默认值，容忍旧版/截断数据
    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> PlanState:
        current = data.get("current_task_id")
        return cls(
            version=int(data.get("version", 1)),
            status=data.get("status", "active"),
            current_task_id=int(current) if current is not None else None,
            tasks=[Task.from_dict(t) for t in data.get("tasks", [])],
            created_at=str(data.get("created_at", "")),
            updated_at=str(data.get("updated_at", "")),
        )

    # 按 id 查找任务；不存在返回 None
    def get_task(self, task_id: int) -> Task | None:
        for t in self.tasks:
            if t.id == task_id:
                return t
        return None

    # 依赖就绪判定：所有 depends_on 任务均为 completed 才可开始
    def is_ready(self, task: Task) -> bool:
        return all(
            (dep := self.get_task(dep_id)) is not None and dep.status == "completed"
            for dep_id in task.depends_on
        )

    # 返回未完成的依赖 id 列表（供拒绝消息展示）
    def incomplete_deps(self, task: Task) -> list[int]:
        return [
            dep_id
            for dep_id in task.depends_on
            if (dep := self.get_task(dep_id)) is None or dep.status != "completed"
        ]

    # 是否所有任务均已完成
    def all_completed(self) -> bool:
        return bool(self.tasks) and all(t.status == "completed" for t in self.tasks)

    # 检测 depends_on 中的环；存在环时返回构成环的 id 序列（首尾相同），否则返回 None
    def find_cycle(self) -> list[int] | None:
        # 白灰黑三色 DFS；plan 任务 id 为 1..N，依赖必在集合内（创建时已校验）
        WHITE, GRAY, BLACK = 0, 1, 2
        color = {t.id: WHITE for t in self.tasks}

        def dfs(node: int, stack: list[int]) -> list[int] | None:
            color[node] = GRAY
            stack.append(node)
            task = self.get_task(node)
            for dep_id in (task.depends_on if task else []):
                if color.get(dep_id, BLACK) == GRAY:
                    # 回边命中：从栈中回溯出完整环路径
                    idx = stack.index(dep_id)
                    return stack[idx:] + [dep_id]
                if color.get(dep_id, BLACK) == WHITE:
                    found = dfs(dep_id, stack)
                    if found is not None:
                        return found
            stack.pop()
            color[node] = BLACK
            return None

        for t in self.tasks:
            if color[t.id] == WHITE:
                found = dfs(t.id, [])
                if found is not None:
                    return found
        return None
