"""TUI 组件测试：快捷键绑定、历史会话选择器与权限选择菜单的键盘交互。

用 Textual 的 headless 驱动（run_test）真实投递按键，覆盖：
- Ctrl+C / Ctrl+Q 为 priority 绑定，一次按键即退出
- SessionPicker 可用 ↑↓ 移动高亮、Enter 恢复、Esc 新建
- PermissionSelect 可用 ↑↓ 移动高亮、Enter 确认
"""

from __future__ import annotations

from textual.app import App, ComposeResult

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
