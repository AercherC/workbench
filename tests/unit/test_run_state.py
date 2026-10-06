"""run_state 向后兼容与终态 reconciliation 的最小持久化回归测试。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from kama_claude.core.config import KamaConfig
from kama_claude.core.events.bus import EventBus
from kama_claude.core.run_state import read_run_checkpoint
from kama_claude.core.runner import AgentRunner


# 功能：旧 checkpoint 缺少新增 marker 时仍可读取，并按未终结状态完成一次收敛。
# 设计：实际走 scanner 和 reconciliation，而不是只断言读取函数接受缺省字段。
@pytest.mark.asyncio
async def test_old_checkpoint_without_terminal_marker_reconciles_once(tmp_path: Path) -> None:
    run_path = tmp_path / "sess-old" / "runs" / "run-old"
    run_path.mkdir(parents=True)
    checkpoint = run_path / "run_state.json"
    checkpoint.write_text(
        json.dumps(
            {
                "version": 1,
                "run_id": "run-old",
                "goal": "old checkpoint",
                "step": 2,
                "status": "success",
                "phase": "step_finished",
                "messages": [],
                "pending_tool_calls": [],
                "pending_tool": None,
            }
        )
        + "\n",
        encoding="utf-8",
    )

    loaded = read_run_checkpoint(checkpoint)
    assert loaded is not None
    assert "terminal_finalized" not in loaded

    runner = AgentRunner(KamaConfig(), bus=EventBus())
    assert await runner.reconcile_terminal_runs(tmp_path) == 1
    assert await runner.reconcile_terminal_runs(tmp_path) == 0

    reconciled = json.loads(checkpoint.read_text(encoding="utf-8"))
    assert reconciled["terminal_finalized"] is True
    events = [
        json.loads(line)
        for line in (run_path / "events.jsonl").read_text(encoding="utf-8").splitlines()
        if line
    ]
    assert len([event for event in events if event.get("type") == "run.finished"]) == 1
