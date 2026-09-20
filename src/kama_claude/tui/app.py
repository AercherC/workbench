from __future__ import annotations

import asyncio
import json
import logging
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from rich.markdown import Markdown
from textual import events
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import VerticalScroll
from textual.css.query import NoMatches
from textual.markup import escape
from textual.message import Message
from textual.widget import Widget
from textual.widgets import Label, Static, TextArea

from kama_claude.core.config import KamaConfig
from kama_claude.core.permissions.policy import PermissionMode
from kama_claude.core.skills.loader import SkillLoader
from kama_claude.core.transport.socket_client import IpcError, SocketClient

log = logging.getLogger(__name__)


def _preview(s: str, n: int) -> str:
    return s[:n] + "…" if len(s) > n else s




def _params_str(params: dict[str, Any]) -> str:
    return json.dumps(params, ensure_ascii=False, indent=2)


# 从工具参数中提取最适合摘要展示的关键字段
def _param_summary(tool_name: str, params: dict[str, Any], max_len: int = 72) -> str:
    keys_by_tool = {
        "read_file": ("path",),
        "write_file": ("path",),
        "list_dir": ("path", "max_depth"),
        "bash": ("command",),
        "note_save": ("content",),
    }
    keys = keys_by_tool.get(tool_name, ())
    parts = [f"{key}={params[key]!r}" for key in keys if key in params]
    if not parts:
        parts = [f"{key}={value!r}" for key, value in list(params.items())[:2]]
    return _preview(", ".join(parts), max_len)


# 从工具输出提取一行式结果摘要：多行输出给行数+首行预览，单行给预览
def _result_brief(output: str, max_len: int = 56) -> str:
    text = output.strip()
    if not text:
        return ""
    lines = text.splitlines()
    if len(lines) > 1:
        head = _preview(lines[0].strip(), max(max_len - 14, 16))
        return f"{len(lines)} lines · {head}"
    return _preview(lines[0], max_len)


class LLMStreamBlock(Static):
    """在同一个 Static widget 中累积 LLM 流式 token。"""

    DEFAULT_CSS = "LLMStreamBlock { padding: 0 2; color: $text; }"

    # 初始化为空文本块
    def __init__(self) -> None:
        super().__init__("")
        self._text = ""
        self._finalized = False

    # 追加一个 token 并刷新显示
    def append_token(self, token: str) -> None:
        if self._finalized:
            return
        self._text += token
        self.update(self._text)

    # 将累积文本渲染为 Markdown，供流式块结束后显示
    def finalize_markdown(self) -> None:
        if self._finalized:
            return
        self._finalized = True
        if self._text.strip():
            self.update(Markdown(self._text, code_theme="monokai"))


class ToolCallBlock(Widget):
    """可折叠的工具调用块：⏺ 动作行 + ⎿ 结果行（对齐 Claude Code 的输出语言）。

    运行中只显示 ⏺ 动作行；完成后续接 ⎿ 结果摘要行（多行输出给行数+首行预览，
    失败给红色 ✗ 错误首行）；点击展开完整 params 与 output。
    """

    DEFAULT_CSS = """
    ToolCallBlock { height: auto; padding: 0 2; color: $text; }
    ToolCallBlock > .summary { color: $text; }
    ToolCallBlock > .detail { display: none; padding: 0 2 0 4; color: $text-muted; }
    ToolCallBlock.expanded > .detail { display: block; }
    """

    # 初始化工具调用信息
    def __init__(self, tool_name: str, params: dict[str, Any]) -> None:
        super().__init__()
        self._tool_name = tool_name
        self._params = params
        self._params_full = _params_str(params)
        self._output = ""
        self._elapsed_ms = 0
        self._is_error = False
        self._finished = False

    def compose(self) -> ComposeResult:
        yield Static(self._summary(), classes="summary")
        yield Static("", classes="detail")

    # 生成摘要行文本（运行中单行 ⏺；完成后续接 ⎿ 结果行）
    def _summary(self) -> str:
        if self._tool_name == "note_save" and self._finished and not self._is_error:
            return (
                f"[green]⏺[/green] note_save  [green]remembered[/green]"
                f"  [dim]{self._elapsed_ms}ms[/dim]"
            )

        params_pre = _param_summary(self._tool_name, self._params)
        line = f"[cyan]⏺[/cyan] [bold]{self._tool_name}[/bold]"
        if params_pre:
            line += f"  [dim]{escape(params_pre)}[/dim]"
        if not self._finished:
            return line + "  [dim]…[/dim]"

        brief = escape(_result_brief(self._output))
        if self._is_error:
            result = f"  [dim]⎿[/dim]  [red]✗ {brief or 'failed'}[/red]"
        elif brief:
            result = f"  [dim]⎿ {brief}[/dim]"
        else:
            result = "  [dim]⎿ (no output)[/dim]"
        hint = "  [dim](click to expand)[/dim]" if self._output else ""
        return f"{line}\n{result}  [dim]{self._elapsed_ms}ms[/dim]{hint}"

    # 工具调用完成时更新结果并刷新摘要（widget 未挂载时跳过 DOM 更新）
    def set_result(self, output: str, elapsed_ms: int, *, is_error: bool = False) -> None:
        self._output = output
        self._elapsed_ms = elapsed_ms
        self._is_error = is_error
        self._finished = True
        if self.children:
            self.query_one(".summary", Static).update(self._summary())

    # 点击时切换展开/折叠状态
    def on_click(self) -> None:
        if not self._finished:
            return
        if "expanded" in self.classes:
            self.remove_class("expanded")
        else:
            detail = self.query_one(".detail", Static)
            detail.update(
                f"[dim]params[/dim]\n{self._params_full}\n\n"
                f"[dim]output[/dim]\n{self._output}\n\n"
                f"[dim]elapsed:[/dim] {self._elapsed_ms}ms"
            )
            self.add_class("expanded")


class PermissionSelect(Static):
    """内联权限选择控件：挂载在日志流中，键盘焦点无需 ModalScreen。"""

    can_focus = True

    DEFAULT_CSS = """
    PermissionSelect {
        height: auto;
        padding: 0 2;
        margin-bottom: 1;
    }
    """

    _CHOICES: tuple[tuple[str, str, str], ...] = (
        ("allow_once", "允许本次", "y / 1"),
        ("deny_once",  "拒绝本次", "n / 2"),
    )
    _KEY_MAP: dict[str, str] = {
        "y": "allow_once",  "1": "allow_once",
        "n": "deny_once",   "2": "deny_once",
    }

    # 用户作出权限决策时发布，携带工具 ID 和决策字符串
    class Decided(Message):
        # 初始化决策消息，存储控件引用、工具 ID 和决策
        def __init__(self, widget: PermissionSelect, tool_use_id: str, decision: str) -> None:
            self.widget = widget
            self.tool_use_id = tool_use_id
            self.decision = decision
            super().__init__()

    # 初始化控件，存储工具 ID（用于 IPC 回复）
    def __init__(self, tool_use_id: str) -> None:
        super().__init__("")
        self._tool_use_id = tool_use_id
        self._cursor = 0

    def on_mount(self) -> None:
        self.update(self._render_ui())
        self.focus()

    # 生成带光标高亮的选项列表文本
    def _render_ui(self) -> str:
        lines: list[str] = []
        for i, (_, label, key_hint) in enumerate(self._CHOICES):
            if i == self._cursor:
                lines.append(f"  [bold cyan]❯ {label}[/bold cyan]  [dim]{key_hint}[/dim]")
            else:
                lines.append(f"    {label}  [dim]{key_hint}[/dim]")
        lines.append("[dim]  ↑↓ navigate   enter confirm[/dim]")
        return "\n".join(lines)

    # 方向键导航；快捷键直接选择；enter 确认光标位置
    def on_key(self, event: events.Key) -> None:
        log.debug("PermissionSelect.on_key  key=%r  char=%r", event.key, event.character)
        key = event.key
        if key in ("up", "k"):
            event.stop()
            self._cursor = (self._cursor - 1) % len(self._CHOICES)
            self.update(self._render_ui())
        elif key in ("down", "j"):
            event.stop()
            self._cursor = (self._cursor + 1) % len(self._CHOICES)
            self.update(self._render_ui())
        elif key == "enter":
            event.stop()
            self._pick(self._CHOICES[self._cursor][0])
        else:
            decision = self._KEY_MAP.get(key)
            if decision is not None:
                event.stop()
                self._pick(decision)

    # 发布决策消息，由宿主 App 负责 IPC 回复和控件清理
    def _pick(self, decision: str) -> None:
        log.debug("PermissionSelect._pick  decision=%s", decision)
        self.post_message(self.Decided(self, self._tool_use_id, decision))


# 把 ISO 8601 时间戳转成本地时区的 "MM-DD HH:MM"，用于会话列表展示
def _short_time(iso: str) -> str:
    if not iso:
        return ""
    try:
        dt = datetime.fromisoformat(iso)
    except ValueError:
        return ""
    if dt.tzinfo is not None:
        dt = dt.astimezone()
    return dt.strftime("%m-%d %H:%M")


# 从 Anthropic messages 的 content 字段抽出纯文本（忽略 tool_use / tool_result 块）
def _extract_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for block in content:
            if isinstance(block, dict) and block.get("type") == "text":
                parts.append(str(block.get("text", "")))
        return "".join(parts)
    return ""


class SessionPicker(Static):
    """历史会话选择器：↑↓ 移动高亮，Enter 恢复，Esc/n 新建。"""

    can_focus = True

    DEFAULT_CSS = """
    SessionPicker {
        height: auto;
        padding: 0 2;
        margin-bottom: 1;
    }
    """

    # 首项固定为"新建会话"，用哨兵值与真实 session_id 区分
    _NEW = "\x00new"
    _MAX_ITEMS = 20

    # 用户做出选择时发布；session_id 为 None 表示新建会话
    class Selected(Message):
        def __init__(
            self, picker: SessionPicker, session_id: str | None
        ) -> None:
            self.picker = picker
            self.session_id = session_id
            super().__init__()

    # 初始化：选项首项为"新建会话"，其余为最近更新的历史会话
    def __init__(self, sessions: list[dict[str, Any]]) -> None:
        super().__init__("")
        self._options: list[tuple[str, str, str]] = [(self._NEW, "＋ 新建会话", "")]
        for item in sessions[: self._MAX_ITEMS]:
            sid = str(item.get("session_id") or "")
            if not sid:
                continue
            title = str(item.get("title") or "").strip() or "(无标题会话)"
            if len(title) > 44:
                title = title[:41] + "..."
            self._options.append((sid, title, _short_time(str(item.get("updated_at") or ""))))
        self._cursor = 0

    def on_mount(self) -> None:
        self.update(self._render_ui())
        self.focus()

    # 渲染选项列表，当前项用 ❯ 高亮
    def _render_ui(self) -> str:
        lines = [
            "[bold]选择会话[/bold]  "
            "[dim]↑↓ 移动 · Enter 恢复 · r 续跑(Context Reset) · Esc 新建[/dim]"
        ]
        for i, (_sid, title, ts) in enumerate(self._options):
            ts_part = f"  [dim]{ts}[/dim]" if ts else ""
            if i == self._cursor:
                lines.append(f"  [bold cyan]❯ {title}[/bold cyan]{ts_part}")
            else:
                lines.append(f"    {title}{ts_part}")
        return "\n".join(lines)

    # 方向键移动、Enter 确认、Esc/n 新建
    def on_key(self, event: events.Key) -> None:
        key = event.key
        if key in ("up", "k"):
            event.stop()
            self.move(-1)
        elif key in ("down", "j"):
            event.stop()
            self.move(1)
        elif key == "enter":
            event.stop()
            self.confirm()
        elif key in ("escape", "n"):
            event.stop()
            self.choose_new()

    # 移动高亮项；同时供 App 层按键兜底调用
    def move(self, delta: int) -> None:
        if not self._options:
            return
        self._cursor = (self._cursor + delta) % len(self._options)
        self.update(self._render_ui())

    # 确认当前高亮项
    def confirm(self) -> None:
        if not self._options:
            return
        sid = self._options[self._cursor][0]
        self.post_message(self.Selected(self, None if sid == self._NEW else sid))

    # 放弃恢复，直接开新会话
    def choose_new(self) -> None:
        self.post_message(self.Selected(self, None))


class CheckpointPicker(Static):
    """checkpoint 选择器：↑↓ 移动高亮，Enter 回退到选中检查点，Esc 取消。"""

    can_focus = True

    DEFAULT_CSS = """
    CheckpointPicker {
        height: auto;
        padding: 0 2;
        margin-bottom: 1;
    }
    """

    _MAX_ITEMS = 20

    # 用户做出选择时发布；sha 为 None 表示取消回退
    class Selected(Message):
        def __init__(self, picker: CheckpointPicker, sha: str | None) -> None:
            self.picker = picker
            self.sha = sha
            super().__init__()

    # 初始化：选项来自 workspace.checkpoints 的结果（最新在前）
    def __init__(self, checkpoints: list[dict[str, Any]]) -> None:
        super().__init__("")
        self._options: list[tuple[str, str]] = []
        for item in checkpoints[: self._MAX_ITEMS]:
            sha = str(item.get("sha") or "")
            message = str(item.get("message") or "").strip()
            if sha:
                self._options.append((sha, message))
        self._cursor = 0

    def on_mount(self) -> None:
        self.update(self._render_ui())
        self.focus()

    # 渲染选项列表，当前项用 ❯ 高亮
    def _render_ui(self) -> str:
        lines = ["[bold]回退到检查点[/bold]  [dim]↑↓ 移动 · Enter 回退 · Esc 取消[/dim]"]
        for i, (_sha, label) in enumerate(self._options):
            if i == self._cursor:
                lines.append(f"  [bold cyan]❯ {label}[/bold cyan]")
            else:
                lines.append(f"    {label}")
        return "\n".join(lines)

    # 方向键移动、Enter 确认、Esc 取消
    def on_key(self, event: events.Key) -> None:
        key = event.key
        if key in ("up", "k"):
            event.stop()
            self.move(-1)
        elif key in ("down", "j"):
            event.stop()
            self.move(1)
        elif key == "enter":
            event.stop()
            self.confirm()
        elif key == "escape":
            event.stop()
            self.post_message(self.Selected(self, None))

    # 移动高亮项
    def move(self, delta: int) -> None:
        if not self._options:
            return
        self._cursor = (self._cursor + delta) % len(self._options)
        self.update(self._render_ui())

    # 确认当前高亮项
    def confirm(self) -> None:
        if not self._options:
            return
        self.post_message(self.Selected(self, self._options[self._cursor][0]))


class PermissionBlock(Static):
    """日志里的权限审批摘要"""

    _LABEL_MAP: dict[str, str] = {
        "allow_once":   "allowed (once)",
        "deny_once":    "denied",
        "timeout":      "⏱ timed out",
        "policy":       "blocked by policy",
        "cancelled":    "cancelled",
        "interrupted":  "interrupted",
    }
    LABEL_MAP = _LABEL_MAP

    # 子类提交消息：用户作出权限决策时发布
    class Resolved(Message):
        def __init__(self, block: PermissionBlock, decision: str) -> None:
            self.block = block
            self.decision = decision
            super().__init__()

    # 初始化审批块，记录工具 ID、名称和参数预览
    def __init__(self, tool_use_id: str, tool_name: str, param_preview: str) -> None:
        self._tool_use_id = tool_use_id
        self._tool_name = tool_name
        self._param_preview = param_preview
        self._resolved = False
        super().__init__(self._pending_text(), classes="log-line")

    def _pending_text(self) -> str:
        preview = f"  [dim]{self._param_preview}[/dim]" if self._param_preview else ""
        return f"[bold red]? permission[/bold red]  [bold]{self._tool_name}[/bold]{preview}"

    # 将块收缩为单行摘要并发布 Resolved 消息
    def _resolve(self, decision: str) -> None:
        if self._resolved:
            return
        self._resolved = True
        allowed = decision == "allow_once"
        icon = "[bold green]✓[/bold green]" if allowed else "[bold red]✗[/bold red]"
        label = self._LABEL_MAP.get(decision, decision)
        preview = f"  [dim]{self._param_preview}[/dim]" if self._param_preview else ""
        self.update(
            f"{icon} permission  [bold]{self._tool_name}[/bold]{preview}  [dim]{label}[/dim]"
        )
        self.post_message(self.Resolved(self, decision))


class SlashCompleteWidget(Static):
    """斜杠命令自动补全弹出框：输入 / 时显示可用 skill 列表并支持键盘筛选与选择。"""

    can_focus = False

    DEFAULT_CSS = """
    SlashCompleteWidget {
        height: auto;
        padding: 0 1;
        margin: 0 2;
        background: $surface;
        border: round $surface-lighten-2;
    }
    """

    # 用户选中某条命令时发布
    class Selected(Message):
        # 初始化，携带被选中的 skill 名称
        def __init__(self, skill_name: str) -> None:
            self.skill_name = skill_name
            super().__init__()

    # 初始化，接收全量 (name, description) 列表
    def __init__(self, items: list[tuple[str, str]]) -> None:
        super().__init__("")
        self._all_items = items
        self._filtered: list[tuple[str, str]] = list(items)
        self._cursor = 0

    # 根据查询字符串筛选列表，重置光标并重新渲染
    def set_query(self, query: str) -> None:
        q = query.lower()
        self._filtered = [(n, d) for n, d in self._all_items if not q or q in n.lower()]
        self._cursor = min(self._cursor, max(0, len(self._filtered) - 1))
        if self.is_attached:
            self._redraw()

    # 向上移动光标并重新渲染
    def move_up(self) -> None:
        if self._filtered:
            self._cursor = (self._cursor - 1) % len(self._filtered)
            self._redraw()

    # 向下移动光标并重新渲染
    def move_down(self) -> None:
        if self._filtered:
            self._cursor = (self._cursor + 1) % len(self._filtered)
            self._redraw()

    # 选中当前光标项并发布 Selected 消息
    def select_current(self) -> None:
        if self._filtered:
            self.post_message(self.Selected(self._filtered[self._cursor][0]))

    # 返回当前是否有可选项
    def has_selection(self) -> bool:
        return len(self._filtered) > 0

    def on_mount(self) -> None:
        self._redraw()

    # 渲染筛选后的命令列表，高亮当前光标项
    def _redraw(self) -> None:
        if not self._filtered:
            self.update("[dim]  no matching commands[/dim]")
            return
        lines: list[str] = []
        for i, (name, desc) in enumerate(self._filtered):
            desc_part = f"  [dim]{desc}[/dim]" if desc else ""
            if i == self._cursor:
                lines.append(f"  [bold cyan]❯ /{name}[/bold cyan]{desc_part}")
            else:
                lines.append(f"    [cyan]/{name}[/cyan]{desc_part}")
        lines.append("[dim]  ↑↓ navigate   tab/enter select   esc dismiss[/dim]")
        self.update("\n".join(lines))


class ChatTextArea(TextArea):
    """支持 Enter 提交、Cmd/Shift/Alt+Enter 换行的多行聊天输入框。"""

    DEFAULT_CSS = """
    ChatTextArea {
        height: auto;
        min-height: 3;
        max-height: 12;
        border: round $surface-lighten-2;
        background: $background;
        padding: 0 1;
        margin: 1 2;
        scrollbar-size-vertical: 1;
    }
    ChatTextArea:focus {
        border: round $accent;
        background: $background;
    }
    """

    # 子类自定义的提交消息，供宿主 App 监听
    class Submitted(Message):
        def __init__(self, area: ChatTextArea) -> None:
            self.text_area = area
            self.value = area.text
            super().__init__()

    # 输入内容以 / 开头且无空格时发布，query 为 / 之后的字符串（可为空串）；None 表示收起弹窗
    class SlashChanged(Message):
        def __init__(self, query: str | None) -> None:
            self.query = query
            super().__init__()

    # 文本变化时检测 / 前缀，通知宿主 App 更新自动补全弹窗
    def on_text_area_changed(self, event: TextArea.Changed) -> None:
        text = self.text
        if text.startswith("/") and " " not in text:
            self.post_message(ChatTextArea.SlashChanged(query=text[1:]))
        else:
            self.post_message(ChatTextArea.SlashChanged(query=None))

    # Enter 提交；↑↓/Tab/Esc 路由到自动补全弹窗；Cmd/Shift/Alt+Enter 插入换行；其余键交回 TextArea
    async def _on_key(self, event: events.Key) -> None:
        key = event.key

        popup: SlashCompleteWidget | None = None
        try:
            popup = self.app.query_one(SlashCompleteWidget)
        except NoMatches:
            popup = None

        if key == "enter":
            event.stop()
            event.prevent_default()
            if popup is not None and popup.has_selection():
                popup.select_current()
                return
            if self.text.strip():
                self.post_message(self.Submitted(self))
            return
        if key in ("alt+enter", "shift+enter", "ctrl+j", "super+enter"):
            event.stop()
            event.prevent_default()
            if not self.read_only:
                self.insert("\n")
            return
        if popup is not None:
            if key == "up":
                event.stop()
                event.prevent_default()
                popup.move_up()
                return
            elif key == "down":
                event.stop()
                event.prevent_default()
                popup.move_down()
                return
            elif key == "tab":
                event.stop()
                event.prevent_default()
                popup.select_current()
                return
            elif key == "escape":
                event.stop()
                event.prevent_default()
                self.post_message(ChatTextArea.SlashChanged(query=None))
                return
        await super()._on_key(event)


class KamaTuiApp(App[None]):
    """KamaClaude TUI：终端滚屏风格，实时展示 agent 执行过程。"""

    TITLE = "KamaClaude"
    # 子类 BINDINGS 会整表替换父类 App.BINDINGS，基类自带的按键因此全部失效。
    # 这里两条都显式声明为 priority=True：
    #   1) priority 让绑定优先于聚焦控件（ChatTextArea 是 TextArea，自带 ctrl+c=copy），
    #      否则焦点在输入框时 Ctrl+C 会被吃掉，表现为"按了没反应、退不出去"；
    #   2) ctrl+c 直接映射 quit，一次按键即退出（基类默认是 help_quit，需连按两次）。
    BINDINGS = [
        Binding("ctrl+c", "quit", "quit", priority=True),
        Binding("ctrl+q", "quit", "quit", priority=True),
        Binding("ctrl+r", "rewind", "rewind", priority=True),
        Binding("f2", "toggle_permission_mode", "permission mode", priority=True),
    ]
    CSS = """
    Screen { background: $background; }
    #header {
        height: 1;
        background: $surface;
        color: $text;
        padding: 0 1;
    }
    #log-view {
        height: 1fr;
        scrollbar-size-vertical: 1;
        scrollbar-size-horizontal: 1;
    }
    #banner { padding: 1 2 0 2; }
    Static.user-turn { color: $text; padding: 1 2 0 2; }
    Static.run-header { color: $text-muted; padding: 1 2 0 2; }
    Static.step-divider { color: $text-muted; padding: 0 2; }
    Static.run-ok { color: green; padding: 0 2 1 2; }
    Static.run-err { color: red; padding: 0 2 1 2; }
    Static.log-line { padding: 0 2; }
    """

    # 紧凑横幅：安静的开发者工具审美（对齐 desktop/DESIGN.md），不再用 6 行 ASCII 占屏
    _BANNER = (
        "[bold cyan]◆ KamaClaude[/bold cyan]  [dim]local agent runtime[/dim]\n"
        "[dim]输入消息开始对话 · 键入 / 触发 skill · ctrl+c / ctrl+q 退出[/dim]"
    )

    # 忙碌指示的 braille spinner 帧（仅 agent 运行中在标题栏动画）
    _SPIN_FRAMES = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"

    # 初始化连接参数和 TUI 内部状态
    def __init__(
        self,
        host: str,
        port: int,
        replay_run_id: str | None = None,
        workspace: str | None = None,
    ) -> None:
        super().__init__()
        self._host = host
        self._port = port
        self._replay_run_id = replay_run_id
        # 会话绑定的 workspace；fallback 在 TUI client 侧解析为绝对路径
        self._workspace = (
            str(Path(workspace).expanduser().resolve())
            if workspace
            else str(Path.cwd().resolve())
        )
        self._client: SocketClient | None = None
        self._current_llm: LLMStreamBlock | None = None
        self._pending_tool_blocks: dict[str, ToolCallBlock] = {}
        self._pending_permission_blocks: dict[str, PermissionBlock] = {}
        self._permission_selects: dict[str, PermissionSelect] = {}
        self._permission_responding: set[str] = set()
        self._session_id: str | None = None
        self._permission_mode = PermissionMode.ASK
        self._full_access_notice_shown = False
        self._session_picker: SessionPicker | None = None
        self._session_pick_future: asyncio.Future[str | None] | None = None
        self._checkpoint_pick_future: asyncio.Future[str | None] | None = None
        self._busy = False
        self._activity: tuple[str, str] | None = None  # 当前 Agent 活动状态 (kind, message)
        self._last_context_pct: float = 0.0
        self._state: str = "connecting"  # 最近一次标题栏状态（spinner 动画重绘时复用）
        self._spin_i: int = 0
        self._slash_items: list[tuple[str, str]] = []
        self._subagent_run_ids: dict[str, str] = {}  # child run_id -> description
        self._subagent_start_times: dict[str, float] = {}  # child run_id -> start time

    def compose(self) -> ComposeResult:
        yield Label("[bold]KamaClaude[/bold]  [dim]connecting...[/dim]", id="header")
        yield VerticalScroll(id="log-view")
        yield ChatTextArea(id="prompt", show_line_numbers=False)

    def on_mount(self) -> None:
        self._slash_items = self._build_slash_items()
        self._append(Static(self._BANNER, id="banner"))
        self.set_interval(0.12, self._tick_spinner)
        self.run_worker(self._socket_loop(), exclusive=True, name="socket")
        prompt = self.query_one("#prompt", ChatTextArea)
        prompt.disabled = True
        prompt.border_title = "connecting..."

    # 忙碌指示动画帧：仅在 agent 运行中推进，避免空闲时无谓重绘标题栏
    def _tick_spinner(self) -> None:
        if not self._busy:
            return
        self._spin_i = (self._spin_i + 1) % len(self._SPIN_FRAMES)
        self._update_header(self._state)

    # 构建斜杠命令候选列表：内建命令 + 所有已注册 skill
    def _build_slash_items(self) -> list[tuple[str, str]]:
        items: list[tuple[str, str]] = [("compact", "compress context window")]
        try:
            loader = SkillLoader()
            for skill in loader.list_all_skills():
                desc = skill.description.splitlines()[0] if skill.description else ""
                if len(desc) > 60:
                    desc = desc[:57] + "..."
                items.append((skill.name, desc))
        except Exception:
            pass
        return items

    # 根据 / 前缀查询字符串挂载、更新或移除自动补全弹窗
    def on_chat_text_area_slash_changed(self, event: ChatTextArea.SlashChanged) -> None:
        query = event.query
        if query is None:
            try:
                self.query_one(SlashCompleteWidget).remove()
            except NoMatches:
                pass
            return
        try:
            popup = self.query_one(SlashCompleteWidget)
            popup.set_query(query)
        except NoMatches:
            popup = SlashCompleteWidget(self._slash_items)
            self.mount(popup, before="#prompt")
            popup.set_query(query)

    # 用户选中自动补全项后将 /{name} 填入输入框并移除弹窗
    def on_slash_complete_widget_selected(self, event: SlashCompleteWidget.Selected) -> None:
        prompt = self._prompt()
        if prompt is not None:
            prompt.text = f"/{event.skill_name} "
            prompt.move_cursor(prompt.document.end)
        try:
            self.query_one(SlashCompleteWidget).remove()
        except NoMatches:
            pass

    # 记录按键焦点；当 PermissionSelect / SessionPicker 失去焦点后作为兜底处理其快捷键
    def on_key(self, event: events.Key) -> None:
        log.debug("App.on_key  key=%r  focused=%r", event.key, self.focused)

        # 会话选择器激活时优先消费按键（控件未拿到焦点时的兜底路由）
        picker = self._session_picker
        if picker is not None:
            if picker.has_focus:
                return  # 控件自身已处理，正常情况下事件不会冒泡到这里
            key = event.key
            if key in ("up", "k"):
                event.stop()
                picker.move(-1)
            elif key in ("down", "j"):
                event.stop()
                picker.move(1)
            elif key == "enter":
                event.stop()
                picker.confirm()
            elif key in ("escape", "n"):
                event.stop()
                picker.choose_new()
            return

        if not self._pending_permission_blocks:
            return
        try:
            select = self.query_one(PermissionSelect)
            if select.has_focus:
                return  # PermissionSelect 有焦点时自行处理，事件不会冒泡到这里
            key = event.key
            decision = PermissionSelect._KEY_MAP.get(key)
            if decision:
                event.stop()
                select._pick(decision)
            elif key in ("up", "k"):
                event.stop()
                select._cursor = (select._cursor - 1) % len(PermissionSelect._CHOICES)
                select.update(select._render_ui())
            elif key in ("down", "j"):
                event.stop()
                select._cursor = (select._cursor + 1) % len(PermissionSelect._CHOICES)
                select.update(select._render_ui())
            elif key == "enter":
                event.stop()
                select._pick(PermissionSelect._CHOICES[select._cursor][0])
        except Exception:
            pass

    # 退出前尽力关闭当前 session，失败也不阻塞 TUI 退出
    async def action_quit(self) -> None:
        if self._client is not None and self._session_id is not None:
            try:
                # 加超时：daemon 卡死或半断开时不能让 Ctrl+C 退不出去
                await asyncio.wait_for(
                    self._client.send_command("session.close", {"session_id": self._session_id}),
                    timeout=2.0,
                )
            except (IpcError, RuntimeError, OSError, TimeoutError):
                log.warning("failed to close session on quit", exc_info=True)
        self.exit()

    # F2 在当前 session 中循环切换 Ask 与 Full Access，不受 run/pending 输入锁影响
    async def action_toggle_permission_mode(self) -> None:
        """切换当前 session 的权限模式并让 Core 返回实际值。"""
        if self._client is None or self._session_id is None:
            self._append(
                Static("[yellow]未连接会话，无法切换权限模式[/yellow]", classes="log-line")
            )
            return
        target = (
            PermissionMode.FULL_ACCESS
            if self._permission_mode == PermissionMode.ASK
            else PermissionMode.ASK
        )
        await self._set_permission_mode(target)

    # 将输入框提交内容发送给当前 chat session；用 worker 发送，避免 await 阻塞 App 消息泵
    async def on_chat_text_area_submitted(self, event: ChatTextArea.Submitted) -> None:
        content = event.value.strip()
        if not content:
            return
        if content == "/mode" or content.startswith("/mode "):
            event.text_area.text = ""
            parts = content.split()
            if len(parts) == 1:
                if self._client is not None and self._session_id is not None:
                    await self._refresh_permission_mode(self._client, announce=True)
                else:
                    self._append(Static("当前权限模式：ASK · 询问模式", classes="log-line"))
                return
            aliases = {
                "ask": PermissionMode.ASK,
                "full": PermissionMode.FULL_ACCESS,
                "full-access": PermissionMode.FULL_ACCESS,
                "full_access": PermissionMode.FULL_ACCESS,
            }
            mode = aliases.get(parts[1].lower())
            if mode is None:
                self._append(
                    Static(
                        "[yellow]用法：/mode、/mode ask 或 /mode full[/yellow]",
                        classes="log-line",
                    )
                )
            elif self._client is None or self._session_id is None:
                self._append(
                    Static("[yellow]未连接会话，无法切换权限模式[/yellow]", classes="log-line")
                )
            else:
                await self._set_permission_mode(mode)
            return
        # 检测 /compact 指令
        if content == "/compact":
            event.text_area.text = ""
            if self._client is not None and self._session_id is not None and not self._busy:
                self.run_worker(self._do_compact(), name="compact", exclusive=False)
            return
        if self._client is None or self._session_id is None or self._busy:
            self._append(Static("[yellow]agent busy or disconnected[/yellow]", classes="log-line"))
            return
        self._busy = True
        prompt = event.text_area
        prompt.text = ""
        prompt.disabled = True
        prompt.read_only = False
        prompt.border_title = "agent is working..."
        self._append(Static(f"[bold]>[/bold] {content}", classes="user-turn"))
        self._update_header("running")
        self.run_worker(self._do_send_message(content), name="send_message", exclusive=False)

    # 向 Core 读取当前 session 模式，重连和切换会话不依赖 TUI 本地缓存
    async def _refresh_permission_mode(
        self, client: SocketClient, *, announce: bool = False
    ) -> None:
        """同步模式徽标；读取失败时保留上一次显示并记录日志。"""
        if self._session_id is None:
            return
        try:
            result = await client.send_command(
                "permission.mode.get", {"session_id": self._session_id}
            )
            self._permission_mode = PermissionMode(str(result.get("mode", PermissionMode.ASK)))
            self._update_header(self._state)
            if announce:
                self._append(
                    Static(
                        f"当前权限模式：{self._permission_mode_label()}",
                        classes="log-line",
                    )
                )
        except (IpcError, RuntimeError, OSError, ValueError) as exc:
            log.warning("permission.mode.get failed session_id=%s: %s", self._session_id, exc)

    # 向 Core 设置 session 模式并显示行为提示；不会触碰已有审批 Future
    async def _set_permission_mode(self, mode: PermissionMode) -> None:
        """设置模式后立即刷新标题栏，Full Access 首次启用时给出一次提示。"""
        assert self._client is not None
        assert self._session_id is not None
        try:
            result = await self._client.send_command(
                "permission.mode.set",
                {"session_id": self._session_id, "mode": mode.value},
            )
            self._permission_mode = PermissionMode(str(result.get("mode", mode.value)))
        except (IpcError, RuntimeError, OSError, ValueError) as exc:
            self._append(Static(f"[yellow]权限模式切换失败：{exc}[/yellow]", classes="log-line"))
            return
        self._update_header(self._state)
        if self._permission_mode == PermissionMode.FULL_ACCESS:
            if self._full_access_notice_shown:
                return
            self._append(
                Static(
                    "[bold yellow]完全访问已启用[/bold yellow]。普通工具调用将不再询问；"
                    "基线危险操作仍会被拒绝。",
                    classes="log-line",
                )
            )
            self._full_access_notice_shown = True
        else:
            self._append(
                Static(
                    "权限模式已切换为 ASK · 询问模式。需要审批的工具调用将等待你的确认。",
                    classes="log-line",
                )
            )

    # 在 worker 中执行手动压缩命令，完成后显示结果横幅
    async def _do_compact(self) -> None:
        if self._client is None or self._session_id is None:
            return
        self._append(Static("[dim]⚡ compacting context...[/dim]", classes="log-line"))
        try:
            result = await self._client.send_command(
                "session.compact",
                {"session_id": self._session_id, "focus": ""},
            )
            summary_tokens = result.get("summary_tokens", 0)
            saved_tokens = result.get("saved_tokens", 0)
            self._last_context_pct = 0.0
            self._append(Static(
                f"[bold cyan]⚡ Context compacted[/bold cyan]"
                f"  [dim]summary={summary_tokens} tokens  saved≈{saved_tokens} tokens[/dim]",
                classes="log-line",
            ))
        except (IpcError, RuntimeError, OSError) as e:
            self._append(Static(f"[red]compact error: {e}[/red]", classes="log-line"))

    # 在 worker 中执行 IPC 发送，使 App 消息泵在 agent 运行期间仍能处理键盘/焦点等消息
    async def _do_send_message(self, content: str) -> None:
        if self._client is None:
            return
        try:
            await self._client.send_command(
                "session.send_message",
                {"session_id": self._session_id, "content": content},
            )
        except (IpcError, RuntimeError, OSError) as e:
            self._busy = False
            prompt = self._prompt()
            if prompt is not None:
                prompt.disabled = False
                prompt.read_only = False
                prompt.border_title = "type a message — enter to send, ⌘/⇧/⌥+enter for newline"
            self._update_header("ready")
            self._append(Static(f"[red]send error: {e}[/red]", classes="log-line"))

    # 处理内联审批控件的用户决策：先等 Core ack，再收起同一请求控件
    async def on_permission_select_decided(self, msg: PermissionSelect.Decided) -> None:
        tool_use_id = msg.tool_use_id
        decision = msg.decision
        log.info("permission decided tool_use_id=%s decision=%s", tool_use_id, decision)
        if tool_use_id in self._permission_responding:
            return
        self._permission_responding.add(tool_use_id)
        try:
            if self._client is None:
                self._append(
                    Static(
                        "[yellow]permission reply queued: disconnected[/yellow]",
                        classes="log-line",
                    )
                )
                return
            ack = await self._client.send_command(
                "permission.respond",
                {"tool_use_id": tool_use_id, "decision": decision},
            )
            status = str(ack.get("status", ""))
            if status in ("accepted", "duplicate"):
                self._finish_permission_control(
                    tool_use_id,
                    str(ack.get("decision") or decision),
                )
            elif status == "expired":
                self._finish_permission_control(tool_use_id, "timeout")
                self._append(
                    Static("[yellow]permission reply expired[/yellow]", classes="log-line")
                )
            else:
                self._append(
                    Static(
                        "[yellow]permission reply not accepted: "
                        f"{ack.get('message', status)}[/yellow]",
                        classes="log-line",
                    )
                )
        except (IpcError, RuntimeError, OSError) as exc:
            self._append(
                Static(f"[yellow]permission reply failed: {exc}[/yellow]", classes="log-line")
            )
        except Exception:
            log.exception("on_permission_select_decided failed tool_use_id=%s", tool_use_id)
        finally:
            self._permission_responding.discard(tool_use_id)

    # Core ack 成功后收起对应控件；事件晚到或重复到达时保持幂等
    def _finish_permission_control(self, tool_use_id: str, decision: str) -> None:
        """移除指定审批选择框并把日志摘要改成明确终态。"""
        select = self._permission_selects.pop(tool_use_id, None)
        if select is not None:
            try:
                select.remove()
            except Exception:
                log.debug("permission select already detached id=%s", tool_use_id, exc_info=True)
        perm_block = self._pending_permission_blocks.pop(tool_use_id, None)
        if perm_block is not None:
            perm_block._resolve(decision)
        self._set_prompt_for_permission_state()

    # 根据审批控件数量更新输入框；pending 时禁止发送新用户消息
    def _set_prompt_for_permission_state(self) -> None:
        """保持 busy 与审批 pending 的 UI 状态一致。"""
        prompt = self._prompt()
        if prompt is None:
            return
        if self._pending_permission_blocks:
            prompt.disabled = True
            prompt.read_only = False
            prompt.border_title = "permission required"
            return
        if self._busy:
            prompt.disabled = True
            prompt.read_only = False
            prompt.border_title = "agent is working..."
            return
        prompt.disabled = False
        prompt.read_only = False
        prompt.border_title = "type a message — enter to send, ⌘/⇧/⌥+enter for newline"
        prompt.focus()

    # 向日志视图追加一个 widget 并滚动到底部
    def _append(self, widget: Widget) -> None:
        log_view = self.query_one("#log-view", VerticalScroll)
        log_view.mount(widget)
        log_view.scroll_end(animate=False)

    # 结束当前 LLM 流式块（下一个 token 将开启新块）
    def _break_llm(self) -> None:
        if self._current_llm is not None:
            self._current_llm.finalize_markdown()
        self._current_llm = None

    # 将选择控件挂载到 Screen 顶层（#prompt 之前），避免 VerticalScroll 争抢焦点
    def _mount_permission_select(self, select: PermissionSelect) -> None:
        self.mount(select, before="#prompt")

    # 安全获取输入框，便于组件测试中未挂载时跳过 UI 操作
    def _prompt(self) -> ChatTextArea | None:
        try:
            return self.query_one("#prompt", ChatTextArea)
        except Exception:
            return None

    # 生成 context 占用率的彩色进度条（header 用窄条，可调宽度）
    def _render_ctx_bar(self, pct: float, width: int = 20) -> str:
        filled = min(width, int(pct * width))
        bar = "█" * filled + "░" * (width - filled)
        label = f"ctx {pct * 100:.1f}%"
        if pct >= 0.85:
            color = "bold red"
        elif pct >= 0.70:
            color = "yellow"
        else:
            color = "dim"
        return f"[{color}]{label} {bar}[/{color}]"

    # 生成标题栏中的高可见权限模式名称
    def _permission_mode_label(self) -> str:
        """返回用户能直接理解的 Ask/Full Access 双档名称。"""
        if self._permission_mode == PermissionMode.FULL_ACCESS:
            return "FULL ACCESS · 完全访问"
        return "ASK · 询问模式"

    # 根据连接和运行状态刷新顶部标题（含忙碌 spinner 与常驻上下文余量条）
    def _update_header(self, state: str) -> None:
        self._state = state
        try:
            header = self.query_one("#header", Label)
        except NoMatches:
            return
        session = f"  [dim]{self._session_id}[/dim]" if self._session_id else ""
        color = {
            "ready": "green",
            "running": "yellow",
            "disconnected": "red",
            "connecting": "dim",
        }.get(state, "dim")
        # 运行中时用 braille spinner + Agent 活动状态替代泛化的 running
        spinner = self._SPIN_FRAMES[self._spin_i] + " " if self._busy else ""
        # 上下文余量常驻标题栏（llm.usage 不再刷进日志流，见事件路由）
        ctx = (
            f"  {self._render_ctx_bar(self._last_context_pct, width=10)}"
            if self._last_context_pct > 0
            else ""
        )
        activity = ""
        if state == "running" and self._activity is not None:
            kind, message = self._activity
            activity = f"  [cyan]{escape(message)}[/cyan] [dim]({escape(kind)})[/dim]"
        header.update(
            f"[bold]KamaClaude[/bold]  [dim]{self._host}:{self._port}[/dim]"
            f"{session}  [{color}]{spinner}{state}[/{color}]  "
            f"[bold magenta]{self._permission_mode_label()}[/bold magenta]"
            f"{activity}{ctx}"
        )

    # 记录当前 Agent 活动状态并刷新标题；status=idle 时清空，避免留下过期阶段
    def _set_activity(self, kind: str, message: str, status: str) -> None:
        self._activity = None if status == "idle" else (kind, message)
        self._update_header("running" if self._busy else "ready")

    # 管理 SocketClient 生命周期：连接、订阅事件、断线重连
    async def _socket_loop(self) -> None:
        header = self.query_one("#header", Label)

        while True:
            client = SocketClient(self._host, self._port)
            self._client = None
            try:
                await client.connect()
            except (ConnectionRefusedError, OSError):
                log.warning("connection refused %s:%s, retrying", self._host, self._port)
                self._update_header("disconnected")
                await asyncio.sleep(2)
                continue

            log.info("connected to %s:%s", self._host, self._port)
            self._client = client
            self._update_header("connecting")
            loop_task = asyncio.create_task(client.run_event_loop())

            async def on_event(event: dict[str, Any]) -> None:
                self._handle_event(event)

            client.on_event(on_event)

            try:
                loop_task.add_done_callback(
                    lambda t: log.error("loop_task failed: %s", t.exception())
                    if not t.cancelled() and t.exception() is not None
                    else None
                )
                params: dict[str, Any] = {
                    "topics": [
                        "session.*",
                        "run.*",
                        "step.*",
                        "tool.*",
                        "llm.token",
                        "llm.usage",
                        "log.*",
                        "permission.*",
                        "context.*",
                        "subagent.*",
                        "skill.*",
                        "agent.*",
                    ],
                    "scope": "global",
                }
                if self._replay_run_id is not None:
                    params["replay_from_run"] = self._replay_run_id
                await client.send_command("event.subscribe", params)
                await self._attach_session(client)
                await self._refresh_permission_mode(client)
                await self._restore_pending_permissions(client)
                self._set_prompt_for_permission_state()
                self._update_header("ready")
                await loop_task
            except IpcError as e:
                header.update(f"[bold]KamaClaude[/bold]  [red]subscribe error: {e}[/red]")
            finally:
                if not loop_task.done():
                    loop_task.cancel()
                self._client = None
                # 刻意保留 self._session_id：断线重连时用 session.resume 回到同一会话，
                # 而不是每次重连都另开一个空会话（历史上下文会丢）
                prompt = self._prompt()
                if prompt is not None:
                    prompt.disabled = True
                    prompt.read_only = False
                    prompt.border_title = "disconnected, retrying..."
                self._break_llm()
                await client.close()

            self._update_header("disconnected")
            await asyncio.sleep(2)

    # 连接建立后确定本次使用的会话：首次连接让用户在历史会话里选，重连则沿用当前会话
    async def _restore_pending_permissions(self, client: SocketClient) -> None:
        """重连后查询 Core 快照，恢复尚未终结的同一批审批控件。"""
        if self._session_id is None:
            return
        try:
            result = await client.send_command(
                "permission.pending", {"session_id": self._session_id}
            )
        except (IpcError, RuntimeError, OSError) as exc:
            log.warning("permission.pending failed session_id=%s: %s", self._session_id, exc)
            return
        for raw in result.get("pending") or []:
            if not isinstance(raw, dict):
                continue
            self._show_permission_request(raw)

    # 将 permission.requested 事件或 pending 快照渲染为唯一的日志块和选择框
    def _show_permission_request(self, event: dict[str, Any]) -> None:
        """按 tool_use_id 去重，避免事件重放与查询恢复产生两个选择框。"""
        tool_use_id = str(event.get("tool_use_id", ""))
        if not tool_use_id or tool_use_id in self._pending_permission_blocks:
            return
        tool_name = str(event.get("tool_name", ""))
        param_preview = str(event.get("param_preview", ""))
        perm_block = PermissionBlock(tool_use_id, tool_name, param_preview)
        self._pending_permission_blocks[tool_use_id] = perm_block
        self._append(perm_block)
        select = PermissionSelect(tool_use_id)
        self._permission_selects[tool_use_id] = select
        self._mount_permission_select(select)
        self._set_prompt_for_permission_state()

    async def _attach_session(self, client: SocketClient) -> None:
        target: str | None = self._session_id
        if target is None:
            target = await self._ask_session(client)

        if target is not None:
            try:
                resumed = await client.send_command("session.resume", {"session_id": target})
                self._session_id = str(resumed.get("session_id") or target)
                log.info("session resumed session_id=%s", self._session_id)
                self._append(
                    Static(f"[dim]已恢复会话 {self._session_id}[/dim]", classes="log-line")
                )
                await self._replay_history(client, self._session_id)
                return
            except IpcError as exc:
                log.warning("resume failed session_id=%s: %s", target, exc)
                self._append(
                    Static(f"[yellow]恢复会话失败，已改为新建：{exc}[/yellow]", classes="log-line")
                )

        created = await client.send_command(
            "session.create",
            # 与桌面端对齐：会话绑定 workspace，否则文件系统工具只能落在 daemon cwd
            {"mode": "chat", "workspace_path": self._workspace},
        )
        self._session_id = str(created["session_id"])
        log.info("session created session_id=%s", self._session_id)
        self._append(Static(f"[dim]新会话 {self._session_id}[/dim]", classes="log-line"))

    # 拉取历史会话并弹出选择器；无历史或用户选择新建时返回 None
    async def _ask_session(self, client: SocketClient) -> str | None:
        try:
            listed = await client.send_command("session.list", {})
        except (IpcError, RuntimeError, OSError) as exc:
            log.warning("session.list failed: %s", exc)
            return None

        sessions = listed.get("sessions") or []
        if not sessions:
            return None

        picker = SessionPicker(list(sessions))
        self._session_picker = picker
        self._session_pick_future = asyncio.get_running_loop().create_future()
        self.mount(picker, before="#prompt")
        try:
            return await self._session_pick_future
        finally:
            self._session_picker = None
            self._session_pick_future = None
            try:
                picker.remove()
            except Exception:  # noqa: BLE001 — 控件可能已随关屏被一并移除
                log.debug("session picker already detached", exc_info=True)

    # SessionPicker 做出选择后，唤醒 _ask_session 中挂起的 Future
    def on_session_picker_selected(self, event: SessionPicker.Selected) -> None:
        log.info(
            "session picker selected session_id=%s",
            event.session_id,
        )
        fut = self._session_pick_future
        if fut is not None and not fut.done():
            fut.set_result(event.session_id)

    def on_checkpoint_picker_selected(self, event: CheckpointPicker.Selected) -> None:
        log.info("checkpoint picker selected sha=%s", event.sha)
        fut = self._checkpoint_pick_future
        if fut is not None and not fut.done():
            fut.set_result(event.sha)

    # /rewind（D3）：列出当前会话工作区的 kama checkpoint，选中后 reset --hard 回退。
    # 仅空闲态可用（运行中的 run 与 rewind 并发未加锁）；bash 外部副作用不在回退范围
    async def action_rewind(self) -> None:
        if self._client is None or self._session_id is None:
            self._append(Static("[yellow]未连接会话，无法回退[/yellow]", classes="log-line"))
            return
        if self._busy:
            self._append(
                Static("[yellow]run 进行中，等待结束后再回退[/yellow]", classes="log-line")
            )
            return
        try:
            listed = await self._client.send_command(
                "workspace.checkpoints", {"session_id": self._session_id, "limit": 20}
            )
        except (IpcError, RuntimeError, OSError) as exc:
            self._append(
                Static(f"[yellow]读取 checkpoint 失败：{exc}[/yellow]", classes="log-line")
            )
            return
        checkpoints = listed.get("checkpoints") or []
        if not checkpoints:
            self._append(
                Static(
                    "[dim]没有可用的 checkpoint（需先存在 kama checkpoint commit）[/dim]",
                    classes="log-line",
                )
            )
            return

        picker = CheckpointPicker(list(checkpoints))
        self._checkpoint_pick_future = asyncio.get_running_loop().create_future()
        self.mount(picker, before="#prompt")
        try:
            sha = await self._checkpoint_pick_future
        finally:
            self._checkpoint_pick_future = None
            try:
                picker.remove()
            except Exception:  # noqa: BLE001 — 控件可能已随关屏被一并移除
                log.debug("checkpoint picker already detached", exc_info=True)
        if sha is None:
            return
        try:
            result = await self._client.send_command(
                "workspace.rewind", {"session_id": self._session_id, "sha": sha}
            )
        except (IpcError, RuntimeError, OSError) as exc:
            self._append(Static(f"[yellow]回退失败：{exc}[/yellow]", classes="log-line"))
            return
        if result.get("rewound"):
            short = result.get("short")
            self._append(
                Static(
                    f"[green]已回退到 checkpoint {short}[/green]"
                    f" [dim]({result.get('message')})[/dim]",
                    classes="log-line",
                )
            )
        else:
            error = result.get("error")
            self._append(
                Static(f"[yellow]回退被拒绝：{error}[/yellow]", classes="log-line")
            )

    # 把恢复会话的历史消息回放到日志视图，让用户能接续之前的上下文
    async def _replay_history(self, client: SocketClient, session_id: str) -> None:
        try:
            history = await client.send_command("session.get_history", {"session_id": session_id})
        except (IpcError, RuntimeError, OSError) as exc:
            log.warning("get_history failed session_id=%s: %s", session_id, exc)
            return
        for msg in history.get("messages") or []:
            if not isinstance(msg, dict):
                continue
            role = msg.get("role")
            text = _extract_text(msg.get("content")).strip()
            if not text:
                continue
            if role == "user":
                self._append(Static(f"[bold]>[/bold] {text}", classes="user-turn"))
            elif role == "assistant":
                self._append(Static(text, classes="log-line"))

    # 根据事件 type 路由到对应渲染逻辑；捕获异常防止 socket loop 因单个事件崩溃
    def _handle_event(self, event: dict[str, Any]) -> None:
        try:
            self._handle_event_inner(event)
        except Exception:
            log.exception("_handle_event crashed  event_type=%s", event.get("type", "?"))

    # 实际的事件路由逻辑
    def _handle_event_inner(self, event: dict[str, Any]) -> None:
        t = event.get("type", "")

        if t == "llm.token":
            token = event.get("token", "")
            if self._current_llm is None:
                llm_block = LLMStreamBlock()
                self._append(llm_block)
                self._current_llm = llm_block
            self._current_llm.append_token(token)
            return

        self._break_llm()

        if t == "session.waiting_for_input":
            self._busy = False
            prompt = self._prompt()
            if prompt is not None:
                prompt.disabled = False
                prompt.read_only = False
                prompt.border_title = "type a message — enter to send, ⌘/⇧/⌥+enter for newline"
                prompt.focus()
            self._update_header("ready")

        elif t == "session.closed":
            self._busy = False
            prompt = self._prompt()
            if prompt is not None:
                prompt.disabled = True
                prompt.read_only = False
                prompt.border_title = "session closed"
            self._update_header("disconnected")

        elif t == "run.started":
            run_id = event.get("run_id", "")
            goal = event.get("goal", "")
            self._activity = None
            self._append(Static(
                f"[dim]run[/dim]  [cyan]{run_id}[/cyan]  [dim]{_preview(goal, 96)}[/dim]",
                classes="run-header",
            ))

        elif t == "agent.activity":
            # 活动状态层旁路事件：只更新顶部阶段指示，不写入日志流（避免刷屏）
            run_id = event.get("run_id", "")
            if run_id in self._subagent_run_ids:
                return
            activity = event.get("activity") or {}
            self._set_activity(
                str(activity.get("type", "")),
                str(activity.get("message", "")),
                str(activity.get("status", "")),
            )

        elif t == "skill.invoked":
            skill_name = event.get("skill_name", "")
            arguments = event.get("arguments", "")
            args_preview = _preview(arguments, 80) if arguments else ""
            args_part = f"  [dim]{args_preview}[/dim]" if args_preview else ""
            self._append(Static(
                f"[bold cyan]/{skill_name}[/bold cyan]{args_part}",
                classes="log-line",
            ))

        elif t == "subagent.started":
            run_id = event.get("run_id", "")
            description = event.get("description", "")
            self._subagent_run_ids[run_id] = description
            self._subagent_start_times[run_id] = time.monotonic()
            short_id = run_id[:8] if len(run_id) >= 8 else run_id
            self._append(Static(
                f"[dim]┌─[/dim] [cyan]{_preview(description, 72)}[/cyan]  [dim]{short_id}[/dim]",
                classes="log-line",
            ))

        elif t == "subagent.finished":
            run_id = event.get("run_id", "")
            status = event.get("status", "")
            description = self._subagent_run_ids.pop(run_id, event.get("description", ""))
            start = self._subagent_start_times.pop(run_id, None)
            elapsed = f"  [dim]{time.monotonic() - start:.1f}s[/dim]" if start is not None else ""
            desc_part = f"[cyan]{_preview(description, 72)}[/cyan]{elapsed}"
            if status == "success":
                self._append(Static(
                    f"[dim]└─[/dim] [bold green]✓[/bold green] {desc_part}",
                    classes="log-line",
                ))
            else:
                self._append(Static(
                    f"[dim]└─[/dim] [bold red]✗[/bold red] {desc_part}",
                    classes="log-line",
                ))

        elif t == "step.started":
            run_id = event.get("run_id", "")
            if run_id in self._subagent_run_ids:
                return
            step = event.get("step", "")
            self._append(Static(
                f"[dim]· step {step} ·[/dim]",
                classes="step-divider",
            ))

        elif t == "tool.call_started":
            tool_use_id = str(event.get("tool_use_id", ""))
            tool_name = str(event.get("tool_name", ""))
            params = event.get("params") or {}
            run_id = event.get("run_id", "")
            tc_block = ToolCallBlock(tool_name, params)
            if run_id in self._subagent_run_ids:
                tc_block.styles.padding = (0, 2, 0, 6)
            self._pending_tool_blocks[tool_use_id] = tc_block
            self._append(tc_block)

        elif t == "tool.call_finished":
            tool_use_id = str(event.get("tool_use_id", ""))
            elapsed_ms = int(event.get("elapsed_ms") or 0)
            output = str(event.get("output") or "")
            if tool_use_id in self._pending_tool_blocks:
                tc_done = self._pending_tool_blocks.pop(tool_use_id)
                tc_done.set_result(output, elapsed_ms)

        elif t == "tool.call_failed":
            tool_use_id = str(event.get("tool_use_id", ""))
            elapsed_ms = int(event.get("elapsed_ms") or 0)
            error_msg = str(event.get("error_message") or "")
            if tool_use_id in self._pending_tool_blocks:
                tc_done = self._pending_tool_blocks.pop(tool_use_id)
                tc_done.set_result(error_msg, elapsed_ms, is_error=True)

        elif t == "run.finished":
            status = event.get("status", "")
            steps = event.get("steps", 0)
            reason = event.get("reason") or ""
            if status == "success":
                self._append(Static(
                    f"[bold green]✓ completed[/bold green]  [dim]{steps} steps[/dim]",
                    classes="run-ok",
                ))
            else:
                detail = f"  [dim]{reason}[/dim]" if reason else ""
                self._append(Static(
                    f"[bold red]✗ failed[/bold red]{detail}  [dim]{steps} steps[/dim]",
                    classes="run-err",
                ))

        elif t == "llm.usage":
            # 设计拍板：token 用量不刷进日志流（逐调用一行会淹没对话），只在标题栏
            # 常驻一条窄上下文余量条（对齐 Claude Code"用量不进对话流"的取舍）
            run_id = event.get("run_id", "")
            if run_id in self._subagent_run_ids:
                return
            self._last_context_pct = float(event.get("context_pct") or 0.0)
            self._update_header(self._state)

        elif t == "context.compacted":
            orig = int(event.get("original_tokens") or 0)
            summary = int(event.get("summary_tokens") or 0)
            self._last_context_pct = 0.0
            saved_pct = f" · −{max(0, orig - summary) * 100 // orig}%" if orig > 0 else ""
            self._append(Static(
                f"[bold cyan]⚡ context compacted[/bold cyan]"
                f"  [dim]≈{orig} → {summary} tokens{saved_pct} · "
                f"全文见 history_*.txt / events.jsonl[/dim]",
                classes="log-line",
            ))

        elif t == "permission.requested":
            try:
                _focused_repr = repr(self.focused)
            except Exception:
                _focused_repr = "?"
            log.info(
                "permission.requested tool=%s id=%s app.focused=%s",
                event.get("tool_name", ""),
                event.get("tool_use_id", ""),
                _focused_repr,
            )
            self._show_permission_request(event)

        elif t == "permission.granted":
            # 正常响应路径通常已由 permission.respond ack 收起；事件用于重连/迟到事件兜底。
            tool_use_id = str(event.get("tool_use_id", ""))
            if tool_use_id in self._pending_permission_blocks:
                self._finish_permission_control(
                    tool_use_id, str(event.get("decision", "allow_once"))
                )

        elif t == "permission.denied":
            # 处理策略拒绝、超时、取消和断连等终态；用户 deny 的事件也保持幂等。
            tool_use_id = str(event.get("tool_use_id", ""))
            decision = str(event.get("decision", "denied"))
            reason = str(event.get("reason", ""))
            self._finish_permission_control(
                tool_use_id,
                decision if reason in ("", "explicit") else reason,
            )

        elif t == "log.line":
            level = event.get("level", "INFO")
            color = "bold red" if level == "ERROR" else ("yellow" if level == "WARNING" else "dim")
            self._append(Static(
                f"[{color}]{level}[/{color}]  "
                f"[dim]{event.get('source', '')}[/dim]  {event.get('message', '')}",
                classes="log-line",
            ))


# TUI 入口：读取配置并启动 KamaTuiApp
def run(config: KamaConfig, replay_run_id: str | None = None) -> None:
    app = KamaTuiApp(config.host, config.port, replay_run_id=replay_run_id)
    app.run()
