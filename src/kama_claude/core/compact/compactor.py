"""
会话上下文压缩器（两段阶梯式，参考 OpenCode session/compaction.ts 设计）。

职责：在上下文逼近预算时按两段阶梯治理——Tier 1 确定性剪枝（零 LLM 调用），
Tier 2 滚动摘要（只摘要中段、保留头尾原文）；附收益检查与外存取回指针。
架构位置：位于上下文管理层，为 AgentRunner 和 AgentLoop 提供长期信息及窗口控制。

设计依据（2026-09-12 调研）：
- OpenCode：prune 非破坏隐藏、只在释放量足够时执行、最近上下文原文保留在摘要旁、
  官方文档警告"阈值贴太近 → 每步都压缩"（滞回由此而来）；
- Claude Code：摘要要求逐字引用关键标识符防 context drift；旧工具结果用占位符替换；
- 本项目 B 轮实测：琐碎任务上整体摘要可以比原文更大（负收益），收益检查由此而来。

主要流程：触发后先剪枝；剪枝释放不足再做滚动摘要；两次都通过 last_compaction_total
滞回防连续压缩（由 AgentLoop 按 usage 判定）。手动 /compact 路径走 compact_messages，
保持全量摘要语义。
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from kama_claude.core.bus.events import ContextCompactedEvent
from kama_claude.core.events.bus import EventBus

if TYPE_CHECKING:
    from kama_claude.core.context import ExecutionContext
    from kama_claude.core.llm.base import LLMProvider

logger = logging.getLogger(__name__)

_COMPACT_PROMPT = """\
You are compressing an agent conversation into a handoff summary.
Another LLM instance will continue this task from your summary alone — make it complete.

Structure your response with exactly these six sections:

## 1. Original Goal
One sentence describing what the user asked the agent to accomplish.

## 2. Completed Steps
Bullet list of what has been done. Be specific (file paths, commands run, decisions made).

## 3. Key Constraints & Discoveries
Facts learned during the run that affect future decisions \
(e.g., API limitations, file formats, user preferences stated mid-conversation).

## 4. Current File State
For each file that was created or modified: path, a one-line description of its current state.

## 5. Remaining TODOs
Ordered list of what still needs to be done to complete the original goal.

## 6. Critical Data
Any values the next LLM needs verbatim: IDs, tokens, exact error messages, config values \
discovered during the run.

Quote exact file paths, identifiers and error messages verbatim rather than paraphrasing — \
the next instance cannot re-read the conversation, and paraphrase drift breaks continuation.

Be concise. Omit reasoning steps and intermediate attempts. Keep conclusions.\
"""

# Tier 1：剪枝释放低于该字符数（≈3k tokens）不值得一次压缩记录（OpenCode 用 20k tokens，
# 按本项目上下文规模等比缩小）
_PRUNE_MIN_FREED_CHARS = 12_000
# Tier 1：单个 tool_result 内容低于该字符数不剪（改写比保留更浪费）
_PRUNE_BLOCK_MIN_CHARS = 200
# 尾部原文保护窗：最近 N 条消息完全不剪、滚动摘要时整体保留（OpenCode 保留最近 40k
# tokens 安全垫，此处按消息条数表达同等意图）
_ROLLING_TAIL_MESSAGES = 6
# 滚动摘要占位前缀：让模型明确知道这是压缩摘要而非用户的新指令
_SUMMARY_PREFIX = "[CONTEXT COMPACTION SUMMARY — earlier conversation was summarized]\n\n"


# 返回当前 UTC 时间的简短时间戳字符串（用于文件名）
def _ts_compact() -> str:
    return datetime.now(UTC).strftime("%Y%m%d_%H%M%S")


# 粗略 token 估算（字符数 / 4）——用于剪枝/摘要的收益对比，不用于压缩触发判定
# （触发判定在 AgentLoop，用的是真实 API usage）
def estimate_tokens(messages: list[dict[str, Any]]) -> int:
    return sum(len(str(m.get("content", ""))) for m in messages) // 4


@dataclass
class CompactionResult:
    """记录一次压缩的结果：模式、摘要文本与前后令牌估算。"""

    # "prune"（仅确定性剪枝）| "summarize"（滚动 LLM 摘要）
    mode: str
    summary_text: str
    original_token_estimate: int
    summary_tokens: int


class Compactor:
    # 初始化压缩器，绑定事件总线、session 目录和 session ID
    """按两段阶梯压缩上下文：先确定性剪枝，不足时滚动摘要。"""

    def __init__(self, bus: EventBus, session_dir: Path, session_id: str) -> None:
        self._bus = bus
        self._session_dir = session_dir
        self._session_id = session_id

    # 两段阶梯压缩：先剪枝，释放不足时滚动摘要中段并外存原文
    async def compact(
        self,
        context: ExecutionContext,
        provider: LLMProvider,
        focus: str = "",
    ) -> CompactionResult | None:
        est_before = estimate_tokens(context.messages)

        # --- Tier 1：确定性剪枝（零 LLM 调用，尾窗与用户文本不动） ---
        pruned, freed = prune_tool_results(context.messages)
        if freed >= _PRUNE_MIN_FREED_CHARS:
            context.messages = pruned
            est_after = estimate_tokens(context.messages)
            await self._finish(context, est_before, est_after)
            logger.info(
                "context pruned session=%s run=%s freed=%d chars",
                self._session_id, context.run_id, freed,
            )
            return CompactionResult(
                mode="prune",
                summary_text="",
                original_token_estimate=est_before,
                summary_tokens=est_after,
            )

        # --- Tier 2：滚动摘要（head 原文 + 中段摘要 + tail 原文） ---
        msgs = context.messages
        if len(msgs) <= _ROLLING_TAIL_MESSAGES + 1:
            return None  # 消息太少：没有值得摘要的中段（等真正长出来再压）
        head, middle, tail = (
            msgs[:1],
            msgs[1:-_ROLLING_TAIL_MESSAGES],
            msgs[-_ROLLING_TAIL_MESSAGES:],
        )
        result = await self.compact_messages(middle, provider, focus=focus)
        if result is None:
            return None
        # 收益检查：摘要不比它替换的中段小就是负收益（本项目 B 轮实测出现过）
        if result.summary_tokens >= estimate_tokens(middle):
            logger.info(
                "compaction skipped: summary not smaller than middle "
                "(summary=%d middle≈%d) session=%s",
                result.summary_tokens, estimate_tokens(middle), self._session_id,
            )
            return None

        pointer = self._write_history(middle)
        summary_text = result.summary_text
        if pointer:
            # 外存取回指针：摘要敢删的前提是全文有处可查（DeepAgents offload 模式）
            summary_text += (
                f"\n\n[Full purged middle history saved to: {pointer}; "
                "complete tool outputs are in the run events.jsonl. "
                "Use read_file to retrieve details if needed.]"
            )
        self._write_summary(summary_text)
        context.messages = [
            *head,
            {"role": "user", "content": _SUMMARY_PREFIX + summary_text},
            *tail,
        ]
        est_after = estimate_tokens(context.messages)
        await self._finish(context, est_before, est_after)
        logger.info(
            "context compacted session=%s run=%s original≈%d summary=%d tokens",
            self._session_id, context.run_id,
            result.original_token_estimate, result.summary_tokens,
        )
        return CompactionResult(
            mode="summarize",
            summary_text=summary_text,
            original_token_estimate=est_before,
            summary_tokens=est_after,
        )

    # 压缩成功后的共同收尾：打计数、记滞回锚点、发事件
    async def _finish(
        self, context: ExecutionContext, est_before: int, est_after: int
    ) -> None:
        context.compaction_count += 1
        # 滞回锚点：AgentLoop 在全量 usage 再次翻倍前不会重复触发压缩
        context.last_compaction_total = est_after
        await self._bus.publish(
            ContextCompactedEvent(
                session_id=self._session_id,
                run_id=context.run_id,
                original_tokens=est_before,
                summary_tokens=est_after,
                ts=_ts_compact_iso(),
            )
        )

    # 纯函数式压缩：接收消息列表返回整体摘要（手动 /compact 路径沿用全量摘要语义）
    async def compact_messages(
        self,
        messages: list[dict[str, Any]],
        provider: LLMProvider,
        focus: str = "",
    ) -> CompactionResult | None:
        from kama_claude.core.events.bus import EventBus as _Bus

        original_estimate = estimate_tokens(messages)

        history_text = _messages_to_text(messages)
        prompt = _COMPACT_PROMPT
        if focus.strip():
            prompt += f"\n\nIMPORTANT: Pay special attention to: {focus.strip()}"

        compress_request: list[dict[str, object]] = [
            {"role": "user", "content": f"{prompt}\n\n---\n\n{history_text}"}
        ]

        try:
            silent_bus = _Bus()
            response = await provider.chat(
                messages=compress_request,
                tool_schemas=[],
                bus=silent_bus,
                run_id="compact",
                step=0,
                system="You are a helpful assistant that summarizes conversations.",
            )
        except Exception:
            logger.exception("compactor: LLM call failed, skipping compaction")
            return None

        summary_text = response.text.strip()
        if not summary_text:
            logger.warning("compactor: LLM returned empty summary, skipping compaction")
            return None

        summary_tokens = response.usage.output_tokens if response.usage else len(summary_text) // 4

        return CompactionResult(
            mode="summarize",
            summary_text=summary_text,
            original_token_estimate=original_estimate,
            summary_tokens=summary_tokens,
        )

    # 把被摘要替换的中段原文外存为文件，返回路径字符串；失败返回 None（不阻塞压缩）
    def _write_history(self, middle: list[dict[str, Any]]) -> str | None:
        try:
            self._session_dir.mkdir(parents=True, exist_ok=True)
            path = self._session_dir / f"history_{_ts_compact()}.txt"
            path.write_text(_messages_to_text(middle), encoding="utf-8")
            return str(path)
        except Exception:
            logger.exception("compactor: failed to write history offload file")
            return None

    # 将摘要文本写入 session 目录的 summary_<ts>.md
    def _write_summary(self, text: str) -> None:
        try:
            self._session_dir.mkdir(parents=True, exist_ok=True)
            path = self._session_dir / f"summary_{_ts_compact()}.md"
            path.write_text(text, encoding="utf-8")
        except Exception:
            logger.exception("compactor: failed to write summary file")


# 确定性剪枝：把尾部保护窗之外的 tool_result 内容替换为占位符，返回(新列表, 释放字符数)
def prune_tool_results(
    messages: list[dict[str, Any]],
    *,
    tail_keep: int = _ROLLING_TAIL_MESSAGES,
) -> tuple[list[dict[str, Any]], int]:
    """非破坏性剪枝：不删除消息本身（role/结构保留），只清空旧工具输出内容。

    完整输出已在 run 目录 events.jsonl 落盘，占位符即取回指针；
    用户文本块与尾部保护窗内的消息一律不动（对齐 OpenCode 的安全垫语义）。
    """
    pruned: list[dict[str, Any]] = list(messages)
    freed = 0
    cutoff = len(messages) - tail_keep
    for i, msg in enumerate(messages):
        if i >= cutoff or msg.get("role") != "user":
            continue
        content = msg.get("content")
        if not isinstance(content, list):
            continue
        new_blocks: list[Any] = []
        changed = False
        for block in content:
            is_big_tool_result = (
                isinstance(block, dict)
                and block.get("type") == "tool_result"
                and isinstance(block.get("content"), str)
                and len(block["content"]) > _PRUNE_BLOCK_MIN_CHARS
            )
            if is_big_tool_result:
                omitted = len(str(block["content"]))
                new_blocks.append({
                    **block,
                    "content": (
                        f"[pruned: {omitted} chars of tool output; "
                        "full output in the run events.jsonl]"
                    ),
                })
                freed += omitted
                changed = True
            else:
                new_blocks.append(block)
        if changed:
            pruned[i] = {**msg, "content": new_blocks}
    return pruned, freed


# 返回当前 UTC 时间的 ISO 8601 字符串
def _ts_compact_iso() -> str:
    return datetime.now(UTC).isoformat()


# 将消息列表序列化为可供 LLM 阅读的纯文本
def _messages_to_text(messages: list[dict[str, Any]]) -> str:
    parts: list[str] = []
    for msg in messages:
        role = msg.get("role", "unknown").upper()
        content = msg.get("content", "")
        if isinstance(content, str):
            parts.append(f"[{role}]\n{content}")
        elif isinstance(content, list):
            blocks: list[str] = []
            for block in content:
                btype = block.get("type", "")
                if btype == "text":
                    blocks.append(block.get("text", ""))
                elif btype == "tool_use":
                    blocks.append(
                        f"<tool_call name={block.get('name')} id={block.get('id')}>\n"
                        f"{block.get('input', {})}\n</tool_call>"
                    )
                elif btype == "tool_result":
                    blocks.append(
                        f"<tool_result id={block.get('tool_use_id')}>\n"
                        f"{block.get('content', '')}\n</tool_result>"
                    )
            parts.append(f"[{role}]\n" + "\n".join(blocks))
    return "\n\n".join(parts)
