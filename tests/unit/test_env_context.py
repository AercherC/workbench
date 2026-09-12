"""
环境上下文注入单元测试（对齐 Claude Code 的 <env> 注入模式）。

职责：验证 build_environment_context 的机器事实渲染与 ExecutionContext.system_prompt
的 Environment 小节注入，以及 AgentRunner 把环境块接进 system prompt 的接线。
架构位置：位于测试层，不参与生产运行。
主要流程：构造 workspace/上下文/桩 provider，断言环境块内容与注入位置。
"""

from __future__ import annotations

import platform
from datetime import UTC, datetime
from pathlib import Path

from kama_claude.core.config import KamaConfig
from kama_claude.core.context import (
    ExecutionContext,
    build_environment_context,
)
from kama_claude.core.events.bus import EventBus
from kama_claude.core.llm.types import LlmResponse
from kama_claude.core.runner import AgentRunner

# --- build_environment_context ------------------------------------------------


# 功能：环境块包含 cwd、git 状态、平台与 UTC 日期四项机器事实
# 设计：用 tmp_path（无 .git）作为 workspace，逐项断言——这些是模型适配路径风格
# 与平台差异的最低事实集，缺一即失去注入意义
def test_environment_context_contains_core_facts(tmp_path: Path) -> None:
    env = build_environment_context(tmp_path)
    assert f"Working directory: {tmp_path}" in env
    assert "Is a git repository: no" in env
    assert f"Platform: {platform.system()}" in env
    today = datetime.now(UTC).strftime("%Y-%m-%d")
    assert f"Today's date (UTC): {today}" in env


# 功能：workspace 存在 .git 时 git 状态判定为 yes
# 设计：只做存在性检查是刻意的（不 spawn git 子进程），用目录创建验证该口径
def test_environment_context_detects_git_repo(tmp_path: Path) -> None:
    (tmp_path / ".git").mkdir()
    assert "Is a git repository: yes" in build_environment_context(tmp_path)


# 功能：Windows 平台上声明 bash 工具运行 POSIX bash
# 设计：这是实测最高频失败模式（模型发 cmd 语法）；非 Windows 平台不做此声明，
# 断言与 platform.system() 对齐以保持跨平台可运行
def test_environment_context_shell_hint_on_windows(tmp_path: Path) -> None:
    env = build_environment_context(tmp_path)
    if platform.system() == "Windows":
        assert "send POSIX syntax, not cmd.exe syntax" in env
    else:
        assert "POSIX bash" not in env


# --- ExecutionContext.system_prompt 注入 ---------------------------------------


# 功能：environment_context 非空时渲染为 ## Environment 小节
# 设计：验证小节标题与内容拼接位置——它在行为提示词之后、Global Context 之前，
# 顺序影响后续 cache 前缀稳定性，用整串包含断言钉住
def test_system_prompt_includes_environment_section() -> None:
    ctx = ExecutionContext(
        run_id="r1", goal="g", max_steps=10, environment_context="- Working directory: /w"
    )
    prompt = ctx.system_prompt()
    assert "\n\n## Environment\n- Working directory: /w" in prompt


# 功能：environment_context 缺省为空时不产生空 Environment 小节
# 设计：与 global_context 等既有可空段同一惯例（strip 后跳过），防止出现只有标题的段落
def test_system_prompt_omits_empty_environment() -> None:
    ctx = ExecutionContext(run_id="r1", goal="g", max_steps=10)
    assert "## Environment" not in ctx.system_prompt()


# --- AgentRunner 接线 ----------------------------------------------------------


class _SystemCapturingProvider:
    """记录每次 chat 收到的 system 提示词，返回固定 end_turn 响应。"""

    def __init__(self) -> None:
        self.systems: list[str | None] = []

    async def chat(
        self,
        messages: list[dict[str, object]],
        tool_schemas: list[dict[str, object]],
        bus: EventBus,
        run_id: str,
        *,
        step: int = 0,
        system: str | None = None,
    ) -> LlmResponse:
        self.systems.append(system)
        return LlmResponse(stop_reason="end_turn", text="done")


# 功能：runner 把 build_environment_context 的产物接进 system prompt
# 设计：走真实 run_and_capture 接线（而非只测纯函数），断言 system 含 Environment
# 小节与 daemon cwd——防止未来重构 runner 时悄悄丢掉注入
async def test_runner_injects_environment_into_system_prompt(tmp_path: Path) -> None:
    provider = _SystemCapturingProvider()
    runner = AgentRunner(
        KamaConfig(), bus=EventBus(), provider=provider, runs_dir=tmp_path
    )
    await runner.run_and_capture("goal")
    assert provider.systems and provider.systems[0] is not None
    assert "## Environment" in provider.systems[0]
    assert "Working directory:" in provider.systems[0]
