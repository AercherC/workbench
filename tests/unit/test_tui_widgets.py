"""TUI 组件测试：快捷键绑定、历史会话选择器、权限选择菜单与活动状态指示。

用 Textual 的 headless 驱动（run_test）真实投递按键，覆盖：
- Ctrl+C / Ctrl+Q 为 priority 绑定，一次按键即退出
- SessionPicker 可用 ↑↓ 移动高亮、Enter 恢复、Esc 新建
- PermissionSelect 可用 ↑↓ 移动高亮、Enter 确认
- agent.activity 旁路事件被渲染成顶部阶段指示，并在 idle 终态/新 run 时清空
"""

from __future__ import annotations

from typing import Any

import pytest
from textual.app import App, ComposeResult
from textual.widgets import Label

from kama_claude.tui.app import KamaTuiApp, PermissionSelect, SessionPicker

_SESSIONS: list[dict[str, object]] = [
    {"session_id": "sess-A", "title": "会话A", "updated_at": "2026-09-10T05:00:00+00:00"},
    {"session_id": "sess-B", "title": "会话B", "updated_at": "2026-09-09T04:00:00+00:00"},
]


class _PickerHost(App[None]):
    """承载 SessionPicker 的最小宿主 App，用于捕获选择结果。"""

    def __init__(self, sessions: list[dict[str, object]]) -> None:
        super().__init__()
        self._sessions = sessions
        self.picked: object = "UNSET"

    def compose(self) -> ComposeResult:
        yield SessionPicker(self._sessions)

    def on_session_picker_selected(self, event: SessionPicker.Selected) -> None:
        self.picked = event.session_id


class _PermissionHost(App[None]):
    """承载 PermissionSelect 的最小宿主 App，用于捕获审批决策。"""

    def __init__(self) -> None:
        super().__init__()
        self.decision = "UNSET"

    def compose(self) -> ComposeResult:
        yield PermissionSelect("tool-abc")

    def on_permission_select_decided(self, event: PermissionSelect.Decided) -> None:
        self.decision = event.decision


# Ctrl+C 与 Ctrl+Q 都必须是一次按键即退出的 priority 绑定。
# 若缺少 priority，焦点在输入框（TextArea 自带 ctrl+c=copy）时按键会被控件吃掉。
def test_quit_bindings_are_priority() -> None:
    bindings = {b.key: (b.action, b.priority) for b in KamaTuiApp.BINDINGS}
    assert bindings["ctrl+c"] == ("quit", True)
    assert bindings["ctrl+q"] == ("quit", True)


# 会话列表首项固定为"新建会话"，↑↓ 移动高亮，Enter 选中当前项。
async def test_session_picker_arrow_navigation() -> None:
    host = _PickerHost(_SESSIONS)
    async with host.run_test() as pilot:
        picker = host.query_one(SessionPicker)
        assert picker._cursor == 0
        assert picker.has_focus  # 挂载后需自动获得焦点，否则方向键不会到达控件

        await pilot.press("down")
        assert picker._cursor == 1
        await pilot.press("down")
        assert picker._cursor == 2
        await pilot.press("up")
        assert picker._cursor == 1

        await pilot.press("enter")
        await pilot.pause()

    assert host.picked == "sess-A"


# Esc 表示放弃恢复历史会话、直接开新会话（结果为 None）。
async def test_session_picker_escape_creates_new() -> None:
    host = _PickerHost(_SESSIONS)
    async with host.run_test() as pilot:
        await pilot.press("escape")
        await pilot.pause()

    assert host.picked is None


# 权限菜单同样支持 ↑↓ 高亮 + Enter 确认。
async def test_permission_select_arrow_navigation() -> None:
    host = _PermissionHost()
    async with host.run_test() as pilot:
        select = host.query_one(PermissionSelect)
        assert select._cursor == 0
        assert select.has_focus

        await pilot.press("down")
        assert select._cursor == 1  # 第 2 项为 always_allow
        await pilot.press("enter")
        await pilot.pause()

    assert host.decision == "always_allow"


# --- 活动状态指示（Agent Activity State Layer 的 TUI 侧）-----------------------


def _disable_socket_loop(monkeypatch: pytest.MonkeyPatch) -> None:
    """把 TUI 的 socket 重连工作线程换成空操作，让 headless 测试只承载事件路由。"""
    async def _noop(_self: KamaTuiApp) -> None:
        return None

    monkeypatch.setattr(KamaTuiApp, "_socket_loop", _noop)


def _activity_event(kind: str, message: str, status: str = "active") -> dict[str, Any]:
    """构造一条 daemon 侧 agent.activity 事件的字典形态。"""
    return {
        "type": "agent.activity",
        "run_id": "r1",
        "activity": {
            "type": kind,
            "message": message,
            "status": status,
            "related_tool": "read_file",
            "timestamp": "2026-09-10T00:00:00+00:00",
        },
    }


# 功能：验证 agent.activity 事件把稳定的阶段文案渲染进顶部状态栏，而不是只显示泛化的 running
# 设计：停掉 socket 工作线程后直接投递事件并读取 Label 的渲染文本；这是"用户能看懂 Agent 当前阶段"
#       这一改造目标的唯一可见证据，同时断言 kind 与 message 都在，防止只接了其中一个字段
async def test_activity_rendered_in_header(monkeypatch: pytest.MonkeyPatch) -> None:
    _disable_socket_loop(monkeypatch)
    app = KamaTuiApp("127.0.0.1", 1)
    async with app.run_test() as pilot:
        app._busy = True
        app._handle_event_inner(_activity_event("exploring", "正在读取项目文件"))
        await pilot.pause()

        text = str(app.query_one("#header", Label).render())
        assert "running" in text
        assert "正在读取项目文件" in text
        assert "exploring" in text


# 功能：验证 idle 终态会清空阶段文案，避免标题长期停留在上一轮的过期阶段
# 设计：先点亮 exploring 再投递 idle 终态，断言内部状态与渲染文本同时被清空——两处都查，
#       防止只改状态没刷新标题（用户仍看到旧文案）这类半截修复
async def test_idle_activity_clears_header_indicator(monkeypatch: pytest.MonkeyPatch) -> None:
    _disable_socket_loop(monkeypatch)
    app = KamaTuiApp("127.0.0.1", 1)
    async with app.run_test() as pilot:
        app._busy = True
        app._handle_event_inner(_activity_event("exploring", "正在读取项目文件"))
        await pilot.pause()
        assert app._activity is not None

        app._handle_event_inner(_activity_event("exploring", "任务已完成", status="idle"))
        await pilot.pause()

        assert app._activity is None
        text = str(app.query_one("#header", Label).render())
        assert "正在读取项目文件" not in text
        assert "任务已完成" not in text


# 功能：验证子 Agent 的活动事件不会污染主会话的阶段指示
# 设计：先登记一个 subagent run_id 再投递同 run_id 的活动，断言指示保持为空——
#       与 step.started / llm.usage 既有的"子 Agent 静默"约定保持一致
async def test_subagent_activity_is_ignored(monkeypatch: pytest.MonkeyPatch) -> None:
    _disable_socket_loop(monkeypatch)
    app = KamaTuiApp("127.0.0.1", 1)
    async with app.run_test() as pilot:
        app._subagent_run_ids["r1"] = "child task"
        app._handle_event_inner(_activity_event("executing", "正在修改文件"))
        await pilot.pause()

        assert app._activity is None


# 功能：验证新一轮 run.started 会清空上一轮可能残留的阶段文案
# 设计：在已有点亮状态的前提下投递 run.started，断言指示被复位；覆盖 idle 事件丢失时的兜底路径
async def test_run_started_resets_activity(monkeypatch: pytest.MonkeyPatch) -> None:
    _disable_socket_loop(monkeypatch)
    app = KamaTuiApp("127.0.0.1", 1)
    async with app.run_test() as pilot:
        app._busy = True
        app._handle_event_inner(_activity_event("exploring", "正在读取项目文件"))
        await pilot.pause()
        assert app._activity is not None

        app._handle_event_inner(
            {"type": "run.started", "run_id": "r2", "goal": "next goal", "ts": "t"}
        )
        await pilot.pause()

        assert app._activity is None
