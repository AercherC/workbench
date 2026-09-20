"""
Agent 执行上下文。

职责：保存单次 run 的目标、消息、步骤和状态，并生成系统提示词。
架构位置：位于 Core 核心运行层，连接 IPC 服务、Agent 执行循环及各领域组件。
主要流程：Runner 注入历史和约束，AgentLoop 持续追加交互，最终从上下文读取结果与用量。
"""

from __future__ import annotations

import platform
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

DEFAULT_AGENT_SYSTEM_PROMPT = (
    "You are a task-execution agent. "
    "Complete the user's goal using the available tools when external information "
    "or actions are required. "
    "Base your answer on tool results rather than assumptions when tools can verify the facts. "
    "If a tool fails, use the error result to decide whether to retry, choose another approach, "
    "or explain the limitation. "
    "When the user's goal is fully completed, provide a concise final answer "
    "and stop calling tools. "
    "Verification-only scratch files should be removed before completion unless they are "
    "intentionally useful regression tests; if retained, explain why."
)

_BUDGET_REMINDER = (
    "## Execution Budget\n"
    "- current step: {step}\n"
    "- max steps: {max_steps}\n"
    "- remaining agentic steps: {remaining}\n\n"
    "If the requested work is already verified, stop using tools and provide the final "
    "answer now. Do not rebuild plans, repeat successful checks, or perform optional "
    "bookkeeping solely to consume remaining steps."
)

_FINAL_TURN_REMINDER = (
    "## Final Turn\n"
    "This is the final turn. Do not call tools. Summarize verified completed work and "
    "clearly state any remaining work."
)

# 长任务纪律（D4，提示层零新机制）：goal 较长/显式开启时追加进 system prompt 的工作约定。
# 只是把"先拆解、逐项推进、里程碑记笔记、随手验证"写成约定——机制面（plan 每步重渲染、
# A2 提醒、结束仪式）均已存在，纪律提示让它们被模型真正用起来
LONG_TASK_DISCIPLINE_PROMPT = (
    "## Long-Task Discipline\n"
    "You are working on a long-running task. Working agreement for this run:\n"
    "1. Before starting work, break the goal down with task_plan into a short list of "
    "concrete, verifiable tasks.\n"
    "2. Work one task at a time: mark it in_progress with task_update when you start it, "
    "and mark it completed as soon as it is done — before moving on.\n"
    "3. At every milestone (a task completed, an important decision, a discovered "
    "constraint), save the durable facts with note_save so a future session can pick up "
    "the work without this conversation.\n"
    "4. Verify as you go: after structured writes, run the relevant tests/lint via bash "
    "or re-read the changed files before counting the work as done.\n"
    "The plan below is re-rendered into your context every step and survives compaction — "
    "keep it accurate instead of tracking progress mentally."
)


def build_model_identity(model: str) -> str:
    """根据明确配置的模型名生成身份声明，不从接入端点推断厂商。"""
    if not model or "claude" in model.lower():
        return ""
    return f"You are the model '{model}'. Do not claim to be Anthropic's Claude."


# 构建 Environment 上下文块：workspace root / cwd / git / 平台 / 日期等机器事实
def build_environment_context(workspace: Path | None) -> str:
    """把运行环境的客观事实渲染为 markdown 列表；模型据此适配路径风格与平台差异。

    只读文件系统元数据（.git 存在性），不 spawn 子进程、不做网络调用；
    workspace 为 None 时回退 daemon cwd，与文件系统工具的 None 语义一致。
    """
    root = workspace if workspace is not None else Path.cwd()
    is_git_repo = (root / ".git").exists()
    system_name = platform.system()
    lines = [
        f"- Workspace root: {root}",
        f"- Current working directory: {root}",
        f"- Working directory: {root}",
        f"- Is a git repository: {'yes' if is_git_repo else 'no'}",
        f"- Platform: {system_name} {platform.release()}",
        "- Today's date (UTC): " + datetime.now(UTC).strftime("%Y-%m-%d"),
    ]
    if system_name == "Windows":
        # Windows 上 bash 工具运行真实 Git Bash（见 tools/builtin/bash.py）；不声明此事时
        # 模型最典型的失败就是发送 cmd 语法——实测记录在 MEMORY.md 的已知缺口里
        lines.insert(
            3,
            "- Shell for the bash tool: POSIX bash (Git Bash); "
            "send POSIX syntax, not cmd.exe syntax",
        )
    return "\n".join(lines)


@dataclass
class ExecutionContext:
    """保存一次 Agent run 的消息、步骤、约束、用量和最终状态。"""

    run_id: str
    goal: str
    max_steps: int
    # 模型名称来自运行配置，仅用于在提示词层声明非 Claude 模型身份。
    model: str = ""
    prefill_messages: list[dict[str, Any]] = field(default_factory=list)
    session_notes: str = ""
    global_context: str = ""
    project_context: str = ""
    # 本次 run 的唯一 workspace 根；文件工具和 Bash 默认 cwd 都由此派生
    workspace_root: Path | None = None
    # 机器环境事实（cwd/git/平台/日期），由 runner 经 build_environment_context 注入
    environment_context: str = ""
    # 本次 run 内自动压缩发生次数；0 表示消息列表仍是"prefill + 追加"形态
    compaction_count: int = 0
    # 上次压缩完成时的全量 token 锚点（压缩器写入）；AgentLoop 据此做滞回：
    # 锚点翻倍前不重复触发压缩（OpenCode 文档记载的"每步都压缩"陷阱）
    last_compaction_total: int = 0
    messages: list[dict[str, Any]] = field(default_factory=list)
    step: int = 0
    status: str = "running"  # "running" | "success" | "failed"
    reason: str | None = None
    result: str = ""
    # skill 或 subagent 角色可覆盖默认 system prompt
    system_prompt_override: str | None = None
    # 长任务纪律（D4）：True 时 system prompt 追加工作约定段；默认 False=现状零差异
    long_task_discipline: bool = False
    # Planning State 渲染器（runner 注入 PlanManager.render_plan）；返回空串时不注入。
    # 用闭包而非直接依赖 task 模块，保持本上下文的零领域依赖。
    plan_renderer: Callable[[], str] | None = None

    # 初始化消息历史，优先使用 session 完整回放内容
    def __post_init__(self) -> None:
        if self.prefill_messages:
            self.messages = [dict(m) for m in self.prefill_messages]
        elif not self.messages:
            self.messages.append({"role": "user", "content": self.goal})

    # 返回当前 run 的完整 system prompt；有 override 时替换默认 Agent 行为提示词。
    def system_prompt(self) -> str:
        agent_prompt = self.system_prompt_override or DEFAULT_AGENT_SYSTEM_PROMPT
        parts: list[str] = []
        identity = build_model_identity(self.model)
        if identity:
            parts.append(identity + "\n\n")
        parts.append(agent_prompt)
        if self.environment_context.strip():
            parts.append("\n\n## Environment\n" + self.environment_context.strip())
        if self.global_context.strip():
            parts.append("\n\n## Global Context\n" + self.global_context.strip())
        if self.project_context.strip():
            parts.append("\n\n## Project Context\n" + self.project_context.strip())
        if self.session_notes.strip():
            parts.append(
                "\n\n## Session Notes\n"
                + self.session_notes.strip()
                + "\n\nRemember important durable facts by calling note_save."
            )
        if self.long_task_discipline:
            parts.append("\n\n" + LONG_TASK_DISCIPLINE_PROMPT)
        remaining = max(0, self.max_steps - self.step)
        if remaining <= 3:
            budget_prompt = (
                _FINAL_TURN_REMINDER
                if remaining <= 1
                else _BUDGET_REMINDER.format(
                    step=self.step, max_steps=self.max_steps, remaining=remaining
                )
            )
            parts.append("\n\n" + budget_prompt)
        if self.plan_renderer is not None:
            plan_section = self.plan_renderer()
            if plan_section.strip():
                parts.append("\n\n" + plan_section.strip())
        return "".join(parts)

    # 将 LLM 响应的 content blocks 追加为 assistant 消息
    def add_assistant_message(self, content: list[Any]) -> None:
        self.messages.append({"role": "assistant", "content": content})

    # 将工具调用结果追加为 user 消息；同一步的多个结果共享同一条消息
    def add_tool_result(
        self, tool_use_id: str, content: str, is_error: bool = False
    ) -> None:
        block: dict[str, Any] = {
            "type": "tool_result",
            "tool_use_id": tool_use_id,
            "content": content,
        }
        if is_error:
            block["is_error"] = True

        last = self.messages[-1] if self.messages else None
        if (
            last is not None
            and last["role"] == "user"
            and isinstance(last["content"], list)
            and last["content"]
            and all(b.get("type") == "tool_result" for b in last["content"])
        ):
            last["content"].append(block)
        else:
            self.messages.append({"role": "user", "content": [block]})

    # 向末尾的 user 消息追加步骤级备注文本块（写后验证提醒 / 后台任务完成推送）；
    # goal 纯文本消息升级为块列表就地合并，其余非 user 尾才另起消息——
    # 始终保持 user/assistant 角色交替（Anthropic 协议约束）
    def append_step_note(self, text: str) -> None:
        block: dict[str, Any] = {"type": "text", "text": text}
        last = self.messages[-1] if self.messages else None
        if last is not None and last["role"] == "user":
            content = last["content"]
            if isinstance(content, str):
                last["content"] = [{"type": "text", "text": content}, block]
                return
            if isinstance(content, list):
                last["content"].append(block)
                return
        self.messages.append({"role": "user", "content": [block]})

    # 返回 True 表示 loop 应停止（状态不再是 running）
    def is_done(self) -> bool:
        return self.status != "running"

    # 将 run 标记为成功
    def mark_success(self) -> None:
        self.status = "success"

    # 将 run 标记为失败并记录原因
    def mark_failed(self, reason: str) -> None:
        self.status = "failed"
        self.reason = reason

