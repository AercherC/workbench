"""
长任务纪律提示（D4 long_task_discipline）单元测试。

职责：约束纪律段只随开关进入 system prompt（默认 off=现状零差异），且位于
计划段之前（"The plan below" 与渲染出的 Current Plan 相邻才有指代意义）。
架构位置：位于测试层，直接构造 ExecutionContext 检查提示词组装，不跑 LLM。
主要流程：设 flag → system_prompt() → 断言段落存在/缺省/与 override 及 plan 段的次序。
"""

from __future__ import annotations

import pytest

from kama_claude.core.config import KamaConfig, _apply_env, _apply_toml
from kama_claude.core.context import LONG_TASK_DISCIPLINE_PROMPT, ExecutionContext

# 空渲染器：验证纪律段与计划段的相对次序
_plan_renderer = lambda: "## Current Plan (v1, 0/1 completed)\n[ ] #1: step one"  # noqa: E731


# 功能：开关开启时 system prompt 含完整纪律段
# 设计：直接检查组装产物；断言关键约定（task_plan/task_update/note_save/验证）逐条在场
def test_discipline_present_when_enabled() -> None:
    ctx = ExecutionContext(
        run_id="r1", goal="g", max_steps=5, long_task_discipline=True,
        plan_renderer=_plan_renderer,
    )
    prompt = ctx.system_prompt()
    assert "## Long-Task Discipline" in prompt
    for keyword in ("task_plan", "task_update", "note_save", "tests/lint"):
        assert keyword in prompt, f"discipline must mention {keyword}"
    # 纪律段必须位于计划段之前："The plan below" 与 Current Plan 相邻
    assert prompt.index("Long-Task Discipline") < prompt.index("Current Plan")


# 功能：开关默认关闭时 prompt 与不设 flag 逐字节一致（零差异）
# 设计：默认值=现状是 KamaEval baseline 等价性的硬约束；plan 段照常注入不受影响
def test_discipline_absent_by_default() -> None:
    ctx_with = ExecutionContext(
        run_id="r1", goal="g", max_steps=5, long_task_discipline=True,
        plan_renderer=_plan_renderer,
    )
    ctx_off = ExecutionContext(run_id="r1", goal="g", max_steps=5, plan_renderer=_plan_renderer)
    ctx_none = ExecutionContext(
        run_id="r1", goal="g", max_steps=5, long_task_discipline=False,
        plan_renderer=_plan_renderer,
    )
    assert "Long-Task Discipline" not in ctx_off.system_prompt()
    assert ctx_none.system_prompt() == ctx_off.system_prompt()
    assert ctx_with.system_prompt() != ctx_off.system_prompt()


# 功能：skill/subagent 的 system_prompt_override 与纪律段共存
# 设计：override 只替换默认 Agent 行为提示词，纪律段是独立追加的工作约定，
#       两者叠加而不是互斥——长任务走 skill 入口时约定不丢
def test_discipline_coexists_with_override() -> None:
    ctx = ExecutionContext(
        run_id="r1", goal="g", max_steps=5,
        system_prompt_override="You are a code reviewer.",
        long_task_discipline=True,
    )
    prompt = ctx.system_prompt()
    assert "You are a code reviewer." in prompt
    assert LONG_TASK_DISCIPLINE_PROMPT in prompt


# 功能：[agent] long_task_discipline 能解析布尔开关
# 设计：直接对 KamaConfig 调 _apply_toml，绕过文件系统专注解析映射本身
def test_apply_toml_long_task_discipline() -> None:
    config = KamaConfig()
    _apply_toml(config, {"agent": {"long_task_discipline": True}})
    assert config.agent.long_task_discipline is True


# 功能：[agent] long_task_discipline 非布尔值硬退出
# 设计：未知键防线必须覆盖新键，防止拼写错误的开关被静默忽略
def test_apply_toml_rejects_bad_long_task_discipline() -> None:
    with pytest.raises(SystemExit):
        _apply_toml(KamaConfig(), {"agent": {"long_task_discipline": "on"}})


# 功能：KAMA_LONG_TASK_DISCIPLINE 按既有布尔口径覆盖 config
# 设计：与 KAMA_SESSION_END_RITUAL 同口径走 _apply_env；diag_longhorizon 用例
#       靠环境变量开纪律提示
def test_apply_env_long_task_discipline(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("KAMA_LONG_TASK_DISCIPLINE", "true")
    config = KamaConfig()
    _apply_env(config)
    assert config.agent.long_task_discipline is True
