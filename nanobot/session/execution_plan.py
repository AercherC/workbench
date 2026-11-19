"""会话执行计划的数据合同，供模型恢复和客户端展示共用。"""

from collections.abc import Mapping
from typing import Annotated, Literal, get_args

from pydantic import BaseModel, Field, StringConstraints, ValidationError

EXECUTION_PLAN_KEY = "execution_plan"
MAX_PLAN_OBJECTIVE = 400
MAX_PLAN_STEP = 160
MAX_PLAN_STEPS = 10
PlanStepStatus = Literal["pending", "in_progress", "completed", "blocked"]
PLAN_STEP_STATUSES = get_args(PlanStepStatus)


class PlanStep(BaseModel):
    """描述可核验的阶段目标，以及 Agent 已确认的进度。"""

    title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=MAX_PLAN_STEP)]
    status: PlanStepStatus


class ExecutionPlan(BaseModel):
    """当前会话的一份计划快照，支持执行中调整剩余步骤。"""

    objective: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=MAX_PLAN_OBJECTIVE)]
    steps: list[PlanStep] = Field(min_length=1, max_length=MAX_PLAN_STEPS)
    blocked_by: str | None = Field(default=None, max_length=128)


def execution_plan_from_metadata(metadata: Mapping[str, object]) -> ExecutionPlan | None:
    """读取可展示的计划，兼容尚无计划的旧会话。"""
    value = metadata.get(EXECUTION_PLAN_KEY)
    if value is None:
        return None
    try:
        return ExecutionPlan.model_validate(value)
    except ValidationError:
        return None


def execution_plan_owned_by(metadata: Mapping[str, object], turn_id: str | None) -> ExecutionPlan | None:
    """只让更新此计划的用户请求接管其续跑或终态。"""
    raw = metadata.get(EXECUTION_PLAN_KEY)
    if not turn_id or not isinstance(raw, Mapping) or raw.get("turn_id") != turn_id:
        return None
    return execution_plan_from_metadata(metadata)
