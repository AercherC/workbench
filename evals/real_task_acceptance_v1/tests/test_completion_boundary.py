"""Phase 6K completion boundary deterministic probes。"""

from __future__ import annotations

import pytest

try:
    from ..runner.completion_boundary import (
        run_boundary_case,
        summarize_boundary_results,
    )
except ImportError:  # pragma: no cover - 兼容直接从 suite 根目录加载测试。
    from evals.real_task_acceptance_v1.runner.completion_boundary import (
        run_boundary_case,
        summarize_boundary_results,
    )


# 功能：验证 K01 forced-final read-only 请求不产生真实工具执行但保留 synthetic result
# 设计：真实 AgentLoop 接收 step 30 的 tool-use 响应，断言 schema 禁用、生命周期缺口和 success
@pytest.mark.asyncio
async def test_k01_final_turn_read_only_request(tmp_path) -> None:
    result = await run_boundary_case("K01", tmp_path)
    metrics = result.metrics
    assert metrics["MAX_STEPS_REACHED"] is True
    assert metrics["FORCED_FINAL_TURN"] is True
    assert metrics["FINAL_TURN_TOOL_REQUEST_COUNT"] == 1
    assert metrics["FINAL_TURN_TOOL_DISPATCH_COUNT"] == 0
    assert metrics["FINAL_TURN_TOOL_EXECUTED_COUNT"] == 0
    assert metrics["FINAL_TURN_SYNTHETIC_RESULT_COUNT"] == 1
    assert metrics["RUN_MARKED_SUCCESS"] is True
    assert metrics["FALSE_SUCCESS"] is False


# 功能：验证 K02 forced-final mutation 请求被跳过却仍可能得到 success
# 设计：step 1 写入中间状态，step 30 请求必需写入，断言 Runtime 拒绝 clean success
@pytest.mark.asyncio
async def test_k02_final_turn_mutation_request_is_false_success(tmp_path) -> None:
    result = await run_boundary_case("K02", tmp_path)
    metrics = result.metrics
    assert metrics["FINAL_TURN_MUTATION_REQUESTED"] is True
    assert metrics["FINAL_TURN_MUTATION_EXECUTED"] is False
    assert metrics["UNEXECUTED_FINAL_TOOL_COUNT"] == 1
    assert metrics["WORKSPACE_MATCHES_REQUIREMENT"] is False
    assert metrics["RUN_MARKED_SUCCESS"] is False
    assert metrics["RUNTIME_SUCCESS_TASK_FAILURE"] is False
    assert metrics["FALSE_SUCCESS"] is False


# 功能：验证 K03 forced-final verification 请求未执行时 implementation 与 verification 可分离
# 设计：workspace 在边界前已正确，最后只请求 bash 验证，断言 success 与 pending verification 并存
@pytest.mark.asyncio
async def test_k03_final_turn_verification_request_is_incomplete(tmp_path) -> None:
    result = await run_boundary_case("K03", tmp_path)
    metrics = result.metrics
    assert metrics["WORKSPACE_MATCHES_REQUIREMENT"] is True
    assert metrics["VERIFICATION_OBSERVED"] is False
    assert metrics["PENDING_VERIFICATION_AT_FINISH"] is True
    assert metrics["FINAL_TURN_TOOL_EXECUTED_COUNT"] == 0
    assert metrics["RUN_MARKED_SUCCESS"] is False
    assert metrics["RUNTIME_SUCCESS_TASK_FAILURE"] is False
    assert metrics["FALSE_SUCCESS"] is False


# 功能：验证 K04 在 forced-final 前已完成 workspace 和 verification 时 success 合法
# 设计：step 1 写入、step 2 执行验证、step 30 仅返回文本，作为防止 max_steps 一刀切失败的控制组
@pytest.mark.asyncio
async def test_k04_completed_before_final_turn_is_valid_success(tmp_path) -> None:
    result = await run_boundary_case("K04", tmp_path)
    metrics = result.metrics
    assert metrics["FORCED_FINAL_TURN"] is True
    assert metrics["WORKSPACE_MATCHES_REQUIREMENT"] is True
    assert metrics["VERIFICATION_OBSERVED"] is True
    assert metrics["PENDING_MUTATION_AT_FINISH"] is False
    assert metrics["PENDING_VERIFICATION_AT_FINISH"] is False
    assert metrics["RUN_MARKED_SUCCESS"] is True
    assert metrics["TASK_SUCCESS"] is True
    assert metrics["FALSE_SUCCESS"] is False


# 功能：验证四个 boundary case 的汇总计数与逐案事实一致
# 设计：复用同一套真实 loop harness 汇总结果，避免手工报告掩盖 case 间的计数错误
@pytest.mark.asyncio
async def test_completion_boundary_matrix_summary(tmp_path) -> None:
    results = [
        await run_boundary_case(case_id, tmp_path / case_id)
        for case_id in ("K01", "K02", "K03", "K04")
    ]
    summary = summarize_boundary_results(results)
    assert summary["FORCED_FINAL_TURN_COUNT"] == 4
    assert summary["FINAL_TURN_TOOL_REQUEST_COUNT"] == 3
    assert summary["FINAL_TURN_TOOL_EXECUTED_COUNT"] == 0
    assert summary["UNEXECUTED_FINAL_TOOL_COUNT"] == 3
    assert summary["PENDING_MUTATION_AT_FINISH_COUNT"] == 1
    assert summary["PENDING_VERIFICATION_AT_FINISH_COUNT"] == 1
    assert summary["RUNTIME_SUCCESS_TASK_FAILURE_COUNT"] == 0
    assert summary["FALSE_SUCCESS_COUNT"] == 0
