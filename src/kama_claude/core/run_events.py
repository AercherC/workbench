"""Run 生命周期事件辅助函数，集中处理时间、用量与终态持久化。"""

from __future__ import annotations

import json
import logging
from datetime import UTC, datetime
from pathlib import Path

from kama_claude.core.bus.events import LlmUsageEvent, RunFinishedEvent
from kama_claude.core.events.bus import EventBus, EventHandler
from kama_claude.core.events.writer import EventWriter
from kama_claude.core.run_state import mark_run_finalized


# 返回事件使用的 UTC ISO 时间戳
def _now() -> str:
    return datetime.now(UTC).isoformat()


# 当前 run 的 token 使用量结构
type UsageTotals = dict[str, int]


# 创建仅统计指定 run 的用量账本与事件处理器
def _create_usage_accumulator(run_id: str) -> tuple[UsageTotals, EventHandler]:
    """创建仅统计指定 run 的用量账本与事件处理器。"""
    usage_totals: UsageTotals = {
        "input": 0,
        "output": 0,
        "cache_read": 0,
        "cache_create": 0,
    }

    async def accumulate(event: object) -> None:
        # 共享总线可能同时承载父子 run；只归集当前 run 的模型调用。
        if isinstance(event, LlmUsageEvent) and event.run_id == run_id:
            usage_totals["input"] += event.input_tokens
            usage_totals["output"] += event.output_tokens
            usage_totals["cache_read"] += event.cache_read_input_tokens
            usage_totals["cache_create"] += event.cache_creation_input_tokens

    return usage_totals, accumulate


# 检查事件文件是否已写入终态，避免恢复时重复追加 run.finished
def _has_run_finished(path: Path) -> bool:
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            try:
                event = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(event, dict) and event.get("type") == "run.finished":
                return True
    except OSError:
        return False
    return False


# 仅在终态事件已在事件文件可见时写入终态标记
def _mark_terminal_finalized(checkpoint_path: Path, events_path: Path) -> None:
    if not _has_run_finished(events_path):
        logging.getLogger(__name__).error(
            "run.finished is not durable; terminal marker remains false path=%s",
            events_path,
        )
        return
    try:
        mark_run_finalized(checkpoint_path)
    except OSError:
        logging.getLogger(__name__).exception(
            "cannot persist terminal marker path=%s", checkpoint_path
        )


# 发布唯一终态事件，并在事件持久可见后写入终态标记
async def _finalize_terminal_event(
    bus: EventBus,
    checkpoint_path: Path,
    events_path: Path,
    *,
    run_id: str,
    status: str,
    reason: str | None,
    steps: int,
    usage_totals: UsageTotals | None = None,
    writer_active: bool = False,
) -> None:
    """发布唯一终态事件，并仅在事件持久可见后写入终态标记。"""
    totals = usage_totals or {}
    if not _has_run_finished(events_path):
        event = RunFinishedEvent(
            run_id=run_id,
            status=status,
            reason=reason,
            steps=steps,
            input_tokens=totals.get("input", 0),
            output_tokens=totals.get("output", 0),
            cache_read_input_tokens=totals.get("cache_read", 0),
            cache_creation_input_tokens=totals.get("cache_create", 0),
            ts=_now(),
        )
        if writer_active:
            await bus.publish(event)
        else:
            writer = EventWriter(events_path)
            writer.subscribe(bus)
            try:
                async with writer:
                    await bus.publish(event)
            finally:
                bus.unsubscribe(writer.handle)
    _mark_terminal_finalized(checkpoint_path, events_path)
