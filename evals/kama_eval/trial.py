"""
单次 Trial 执行器。

职责：准备隔离环境 → 运行 Agent → 跑评分器 → 落盘产物 → 清理，产出 TrialResult。
架构位置：位于 Eval 执行层，由 EvalRunner 驱动。
主要流程：env.prepare → adapter.run（异常即 infra_error）→ graders → TrialResult →
recorder.save → env.cleanup。
"""

from __future__ import annotations

import logging
import shutil
import sys
from pathlib import Path
from typing import Literal

from evals.kama_eval.agent.base import AgentAdapter
from evals.kama_eval.environment.base import BaseEnvironment
from evals.kama_eval.execution_diagnostics import archive_workspace_diagnostics
from evals.kama_eval.graders.base import GradingContext, build_grader
from evals.kama_eval.loader import LoadedCase
from evals.kama_eval.metrics import extract_metrics
from evals.kama_eval.recorder import save_artifact
from evals.kama_eval.schema import AgentRunArtifact, MilestoneResult, TrialResult
from evals.kama_eval.trace_eval import capture_run_artifacts

logger = logging.getLogger(__name__)


# 外部依赖故障（模型不可用 / 配额耗尽等）导致的失败属 INFRA_FAILURE，
# 不应计入 Agent 成功率（Phase 13A：48 trial 跑批中 36 个因 429 insufficient balance
# 全被判成 fail，直接污染了 Task Success Rate）。
# 注意："exceeded_max_steps" / "runtime_error" 仍是 Agent 侧失败，不在此列。
INFRA_FAILURE_REASONS = frozenset({"llm_error"})


def classify_infra_failure(agent_status: str, reason: str | None) -> bool:
    """判断一次 Trial 是否因外部依赖故障而失败（不计入 Agent 成功率）。"""
    return agent_status == "failed" and reason in INFRA_FAILURE_REASONS


def classify_false_success(status: str, agent_status: str) -> bool:
    """判断一次 Trial 是否构成 false_success。

    定义（Phase 12 §31）：agent 自报 success 但 Trial 最终判 fail → false_success=True。
    即 agent 声称任务成功，但评分器认定业务结果失败：agent 的 "success" 声明不成立。
    只有 "成功但实际失败" 才算；其余（真成功、Trial pass 但 agent 自称失败等）均不算。
    """
    return agent_status == "success" and status == "fail"


# 仅在 Agent 子进程退出后把评分专用资产合入 workspace。
def overlay_grader_assets(src_dir: Path, workspace: Path) -> None:
    """把评分专用资产（hidden 测试 / 检查脚本）从 <case>/grader 合入 workspace。

    grader 路径不进入 WorkerRequest 或 control_dir，且只在 Agent 退出后合并；
    这避免普通 workspace 工具看到它，但不阻止同一 OS 用户的 shell 访问源路径。
    文件逐项复制合并；不删除 workspace 已有内容。
    """
    for item in src_dir.iterdir():
        target = workspace / item.name
        if item.is_dir():
            if target.exists():
                shutil.rmtree(target)
            shutil.copytree(item, target)
        else:
            target.write_text(item.read_text(encoding="utf-8", errors="replace"), encoding="utf-8")


# 运行单次 Trial，并在异常清理前从 Agent 外部控制目录归档执行事实。
async def run_trial(
    loaded: LoadedCase,
    adapter: AgentAdapter,
    environment: BaseEnvironment,
    output_dir: Path,
    repeat_index: int,
    keep_workspace: bool,
) -> TrialResult:
    case = loaded.case
    env = await environment.prepare(case, loaded.case_dir)
    artifact_dir = output_dir / case.suite / case.id / f"repeat-{repeat_index}"

    try:
        artifact = await adapter.run(case, env)
    except Exception as exc:
        logger.exception("trial infra_error case=%s repeat=%d", case.id, repeat_index)
        execution_fact = archive_workspace_diagnostics(
            env.workspace,
            artifact_dir,
            exc,
            control_dir=env.control_dir,
            session_root=(env.control_dir / "sessions") if env.control_dir else None,
        )
        safe_reason = execution_fact["execution_outcome"].lower()
        failed = AgentRunArtifact(
            run_ids=[],
            agent_status="unknown",
            reason=safe_reason,
            outputs=[],
            events_paths=[],
            workspace=str(env.workspace),
            execution_outcome=execution_fact["execution_outcome"],
            execution_root_cause=execution_fact["root_cause"],
        )
        save_artifact(failed, artifact_dir)
        if not keep_workspace:
            await environment.cleanup(env)
        return TrialResult(
            case_id=case.id,
            repeat_index=repeat_index,
            status="infra_error",
            agent_status="unknown",
            agent_reason=safe_reason,
            artifact_dir=str(artifact_dir),
        )

    # 评分专用资产只在 Agent 子进程退出后 overlay；目录分离不提供 OS 级访问隔离。
    if loaded.grader_dir is not None:
        overlay_grader_assets(loaded.grader_dir, env.workspace)

    graders = [build_grader(g) for g in case.graders]
    # GradingContext：把 per-trial 注入的 runtime 变量（nonce / 评分解释器路径）显式传给 grader；
    # grader 通过 ctx.runtime["..."] 访问，绝不从 case.yaml / request.json 读取
    runtime: dict[str, str] = {}
    if env.nonce:
        runtime["nonce"] = env.nonce
    runtime["python"] = sys.executable  # coding case 跑 hidden pytest 用
    grading_ctx = GradingContext(runtime=runtime)
    grader_results = [g.grade(artifact, env, grading_ctx) for g in graders]

    required = [r for r in grader_results if r.required]
    if required:
        passed = all(r.passed for r in required)
    else:
        passed = artifact.agent_status == "success"
    status: Literal["pass", "fail", "infra_error"] = "pass" if passed else "fail"
    # 外部依赖故障优先于 grader 结论：模型不可用时 grader 的 FAIL 不代表 Agent 能力不足
    if classify_infra_failure(artifact.agent_status, artifact.reason):
        status = "infra_error"
    false_success = classify_false_success(status, artifact.agent_status)

    # 14A 进度诊断：milestone 评分不影响 PASS/FAIL，只生成 MilestoneResult 与进度指标。
    # 主 Grader 仍唯一决定 Trial 状态；milestone 仅用于区分「完成 4/5」与「完成 0/5」两种 FAIL。
    milestone_results: list[MilestoneResult] = []
    progress_completed: int | None = None
    progress_total: int | None = None
    progress_rate: float | None = None
    if case.diagnostics and case.diagnostics.milestones:
        for ms in case.diagnostics.milestones:
            g = build_grader(ms.grader)
            res = g.grade(artifact, env, grading_ctx)
            milestone_results.append(
                MilestoneResult(
                    id=ms.id,
                    passed=res.passed,
                    grader_type=res.grader_type,
                    message=res.message,
                )
            )
        progress_total = len(milestone_results)
        progress_completed = sum(1 for m in milestone_results if m.passed)
        progress_rate = progress_completed / progress_total if progress_total else None

    metrics = extract_metrics(artifact)
    if progress_total is not None:
        assert progress_completed is not None and progress_rate is not None
        metrics["progress_completed"] = progress_completed
        metrics["progress_total"] = progress_total
        metrics["progress_rate"] = progress_rate

    result = TrialResult(
        case_id=case.id,
        repeat_index=repeat_index,
        status=status,
        agent_status=artifact.agent_status,
        agent_reason=artifact.reason,
        graders=grader_results,
        false_success=false_success,
        metrics=metrics,
        artifact_dir=str(artifact_dir),
        milestones=milestone_results,
    )
    save_artifact(artifact, artifact_dir)
    # 双维度评测（Trace 层）：cleanup 前归集 trace/plan/diff 产物并做轨迹分析。
    # 任何 trace 侧异常都不应影响既有 Result 评测语义（降级为 warning）。
    try:
        capture_run_artifacts(artifact, artifact_dir, env, case, result)
    except Exception:
        logger.exception("trace capture failed case=%s repeat=%d", case.id, repeat_index)
    if not keep_workspace:
        await environment.cleanup(env)
    return result
