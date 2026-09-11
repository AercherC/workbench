"""TUI 历史选择器端到端测试：用户实际看到的那一层只列真聊过的会话。

用真实 daemon（隔离会话目录）+ headless TUI 验证：
- 磁盘上存在空会话残留时，选择器只列出有对话记录的会话；
- 一个真会话都没有时，不弹选择器，直接新建会话。

这是"新建会话若没有任何对话记录就不要保留历史"这一诉求唯一可见的证据层：
前面的单元测试锁的是 SessionStore 的判定，这里锁的是用户真正看到的列表。
"""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import Callable
from pathlib import Path

from kama_claude.tui.app import KamaTuiApp, SessionPicker

_TS = "2026-09-10T00:00:00+00:00"


# 在 daemon 的会话目录里落一个会话；with_message 决定它算不算"聊过"
def _seed(root: Path, sid: str, title: str, *, with_message: bool) -> None:
    session_dir = root / sid
    session_dir.mkdir(parents=True, exist_ok=True)
    (session_dir / "meta.json").write_text(
        json.dumps(
            {
                "id": sid,
                "mode": "chat",
                "status": "waiting_for_input",
                "title": title,
                "created_at": _TS,
                "updated_at": _TS,
                "run_ids": [],
                "workspace_path": None,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    if with_message:
        (session_dir / "thread.jsonl").write_text(
            json.dumps({"ts": _TS, "role": "user", "content": "你好"}, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )


# 轮询等待条件成立；TUI 需要先建连、再发 session.list，不能同步断言
async def _wait_for(predicate: Callable[[], bool], timeout_s: float = 25.0) -> bool:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if predicate():
            return True
        await asyncio.sleep(0.1)
    return False


# 功能：磁盘上有空会话残留时，历史选择器只列有对话记录的会话
async def test_picker_lists_only_sessions_with_records(
    running_daemon: object, free_port: int, daemon_sessions_dir: Path
) -> None:
    _seed(daemon_sessions_dir, "sess-empty-residue", "ipc test", with_message=False)
    _seed(daemon_sessions_dir, "sess-real", "真实会话", with_message=True)

    app = KamaTuiApp("127.0.0.1", free_port)
    async with app.run_test() as pilot:
        assert await _wait_for(lambda: bool(app.query(SessionPicker))), "选择器未出现"
        await pilot.pause()
        rendered = app.query_one(SessionPicker)._render_ui()

    assert "真实会话" in rendered
    assert "ipc test" not in rendered
    # 首项固定是"新建会话"，因此恰好一个历史会话时列表只有两项
    assert rendered.count("\n") == 2


# 功能：一个真会话都没有时不弹选择器，直接新建会话
# 设计：这是空会话残留的极端情形——若判定漏了，用户会看到一个只有测试残留的历史列表
async def test_no_picker_when_only_empty_sessions(
    running_daemon: object, free_port: int, daemon_sessions_dir: Path
) -> None:
    _seed(daemon_sessions_dir, "sess-empty-residue", "ipc test", with_message=False)

    app = KamaTuiApp("127.0.0.1", free_port)
    async with app.run_test() as pilot:
        assert await _wait_for(lambda: app._session_id is not None), "未自动新建会话"
        await pilot.pause()
        assert not app.query(SessionPicker)
