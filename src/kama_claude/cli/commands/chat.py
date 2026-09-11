from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from typing import Any

import readchar

from kama_claude.core.config import KamaConfig
from kama_claude.core.transport.socket_client import IpcError, SocketClient

# 权限菜单的纵向选项：每项第一个元素是发给 daemon 的 decision 值，第二个是终端显示文案
_PERMISSION_OPTIONS: list[tuple[str, str]] = [
    ("allow_once", "允许本次"),
    ("always_allow", "总是允许"),
    ("deny_once", "拒绝本次"),
    ("always_deny", "总是拒绝"),
]

# 需要确认的回车键变体（Windows 控制台 Enter 通常返回 \r）
_ENTER_KEYS = {readchar.key.ENTER, "\r", "\n"}


# 在 Windows 控制台启用 VT 转义（ANSI），让方向键原地重绘生效；其它平台是无害的空操作
def _enable_vt() -> bool:
    """在 Windows 控制台启用 VT 转义（ANSI），让方向键原地重绘生效。

    返回是否成功开启。cmd（conhost）默认不开启 VT，`menu.draw()` 的 `\\033[{n}A\\033[J`
    原地重绘依赖它；Windows Terminal 已默认开启，这里只是无害的重复设置。
    """
    if sys.platform != "win32":
        return True  # 非 Windows 终端通常已支持 ANSI
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.GetStdHandle.restype = wintypes.HANDLE
    kernel32.GetStdHandle.argtypes = [wintypes.DWORD]
    kernel32.GetConsoleMode.restype = wintypes.BOOL
    kernel32.GetConsoleMode.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    kernel32.SetConsoleMode.restype = wintypes.BOOL
    kernel32.SetConsoleMode.argtypes = [wintypes.HANDLE, wintypes.DWORD]

    # 之前的写法没设 restype，64 位句柄可能被截断为 32 位，导致 GetConsoleMode 静默失败
    handle = kernel32.GetStdHandle(wintypes.DWORD(-11))  # STD_OUTPUT_HANDLE
    if not handle or handle == wintypes.HANDLE(-1).value:
        return False
    mode = wintypes.DWORD()
    if not kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
        return False
    # ENABLE_VIRTUAL_TERMINAL_PROCESSING = 0x0004
    return bool(kernel32.SetConsoleMode(handle, mode.value | 0x0004))


# VT 是否可用，由 cmd_chat 在启动时通过 _enable_vt() 设定；决定菜单用原地重绘还是退化为追加打印
_VT_ENABLED = True


# 权限选择纵向菜单：记录当前高亮下标，并用 ANSI 控制在原位置重绘
class PermissionMenu:
    # 初始化菜单标题信息与默认高亮项（第一项）
    def __init__(self, tool_name: str, param_preview: str, tool_use_id: str) -> None:
        self.tool_name = tool_name
        self.param_preview = param_preview
        self.tool_use_id = tool_use_id
        self.index = 0
        self._lines = 0  # 当前菜单占据的行数，用于重绘时定位光标

    # 生成菜单的每一行文本，当前项用 ▸ 标记
    def _rows(self) -> list[str]:
        rows = [f"[permission] 请选择对 {self.tool_name} 的处理：{self.param_preview}"]
        for i, (_decision, label) in enumerate(_PERMISSION_OPTIONS):
            marker = "▸" if i == self.index else " "
            rows.append(f"  {i + 1}) {marker} {label}")
        rows.append("  ↑/↓ 移动  Enter 确认  或按数字 1-4")
        return rows

    # 首次绘制或按方向键后重绘：先回到菜单起点并清空其下方，再打印新菜单
    def draw(self) -> None:
        if self._lines:
            if _VT_ENABLED:
                print(f"\033[{self._lines}A\033[J", end="", flush=True)
            else:
                # VT 不可用时无法原地重绘，退化为追加打印（用空行分隔，光标移动仍可见）
                print()
        print("\n".join(self._rows()), flush=True)
        self._lines = len(self._rows())

    # 菜单结束后把光标移到下一行，让后续输出从新行开始（菜单保持可见）
    def close(self) -> None:
        print(flush=True)
        self._lines = 0


# 用 readchar 逐键构建聊天输入行：支持回显、退格与回车提交
class ChatInput:
    def __init__(self) -> None:
        self.text = ""

    # 处理一个按键：回车返回已输入文本，退格删末字符，普通字符回显并暂存；其余返回 None
    def handle_key(self, key: str) -> str | None:
        if key in _ENTER_KEYS:
            text = self.text
            self.text = ""
            return text
        if key in (readchar.key.BACKSPACE, "\x7f"):
            if self.text:
                self.text = self.text[:-1]
                print("\b \b", end="", flush=True)
            return None
        if len(key) == 1:
            self.text += key
            print(key, end="", flush=True)
        return None


class ChatPrinter:
    # 初始化 chat 模式的流式输出状态与待审批的权限菜单
    def __init__(self) -> None:
        self._inline = False
        self.pending_menu: PermissionMenu | None = None

    # 若当前 LLM token 尚未换行，则补一个换行
    def _ensure_newline(self) -> None:
        if self._inline:
            print()
            self._inline = False

    # 按事件类型打印 chat 输出、等待提示与权限选择菜单
    async def handle(self, event: dict[str, Any]) -> None:
        t = event.get("type", "")
        if t == "llm.token":
            # 回复起点若紧跟在提示符行，先换一行再打印 token
            if not self._inline:
                print()
            print(event.get("token", ""), end="", flush=True)
            self._inline = True
        elif t == "tool.call_started":
            self._ensure_newline()
            print(f"[tool] {event.get('tool_name', '')}")
        elif t == "permission.requested":
            self._ensure_newline()
            # 改为纵向菜单：记录待审批信息并绘制初始菜单；主循环负责响应方向键/回车
            self.pending_menu = PermissionMenu(
                event.get("tool_name", ""),
                str(event.get("param_preview", "")),
                str(event.get("tool_use_id", "")),
            )
            self.pending_menu.draw()
        elif t == "session.waiting_for_input":
            self._ensure_newline()
            if self.pending_menu is not None:
                self.pending_menu.close()
                self.pending_menu = None
            print("[waiting for input]")
        elif t == "session.closed":
            self._ensure_newline()
            if self.pending_menu is not None:
                self.pending_menu.close()
                self.pending_menu = None
            print("session closed.")


# 方向键在不同 readchar 版本 / 终端下的表示各不相同：
#   readchar 2.x 在 Windows 返回 ANSI 序列 "\x1b[A"；4.x 返回扫描码 "\x00H"；
#   Git Bash/Mintty 或开了 VT 输入的终端可能直接发 ESC 序列。
# 统一归一化为 'up'/'down'/'left'/'right'，避免版本/终端差异导致方向键失效。
def _normalize_key(ch: str) -> str:
    up = {getattr(readchar.key, "UP", None), "\x00H", "\x00\x48", "\x1b[A", "\x1bOA"}
    down = {getattr(readchar.key, "DOWN", None), "\x00P", "\x00\x50", "\x1b[B", "\x1bOB"}
    if ch in up:
        return "up"
    if ch in down:
        return "down"
    return ch


# 通过 readkey 在事件循环外读取单个按键，不阻塞事件处理；
# 若 readkey 只返回裸 ESC（Mintty / VT 输入模式），续读后续字符拼成完整序列
async def _read_key() -> str:
    ch = await asyncio.to_thread(readchar.readkey)
    if ch == "\x1b":
        seq = ch
        for _ in range(2):  # [ X 两个后续字符拼成完整序列
            seq += await asyncio.to_thread(readchar.readkey)
        ch = seq
    return _normalize_key(ch)


# 异步核心：创建 chat session，循环读取单个按键；权限菜单激活时处理方向键/回车，否则正常编辑聊天消息
async def _chat_async(config: KamaConfig, workspace: str | None = None) -> int:
    client = SocketClient(config.host, config.port)
    try:
        await client.connect()
    except (ConnectionRefusedError, OSError):
        print(f"error: core not running ({config.host}:{config.port})", file=sys.stderr)
        return 1

    printer = ChatPrinter()
    client.on_event(printer.handle)
    loop_task = asyncio.create_task(client.run_event_loop())

    # 确认当前权限选择：发给 daemon 后关闭菜单并提示输入下一条消息
    async def confirm_selection(menu: PermissionMenu) -> None:
        decision = _PERMISSION_OPTIONS[menu.index][0]
        menu.close()
        printer.pending_menu = None
        await client.send_command(
            "permission.respond",
            {"tool_use_id": menu.tool_use_id, "decision": decision},
        )
        print("> ", end="", flush=True)

    try:
        await client.send_command(
            "event.subscribe",
            {
                "topics": ["session.*", "run.*", "tool.*", "llm.token", "permission.*"],
                "scope": "global",
            },
        )
        created = await client.send_command(
            "session.create",
            # 与桌面端对齐：会话绑定 workspace，否则文件系统工具只能落在 daemon cwd
            {"mode": "chat", "workspace_path": workspace or str(Path.cwd())},
        )
        session_id = str(created["session_id"])
        print(f"[session: {session_id}]")

        chat_input = ChatInput()
        print("> ", end="", flush=True)

        while True:
            try:
                key = await _read_key()
            except (EOFError, OSError):
                break  # stdin 关闭或不再可用，结束聊天

            # 有待审批的权限菜单时，按键全部交给菜单处理
            if printer.pending_menu is not None:
                menu = printer.pending_menu
                if key == "up":
                    menu.index = (menu.index - 1) % len(_PERMISSION_OPTIONS)
                    menu.draw()
                elif key == "down":
                    menu.index = (menu.index + 1) % len(_PERMISSION_OPTIONS)
                    menu.draw()
                elif key in ("1", "2", "3", "4"):
                    # 数字直接定位到对应项并确认
                    index = int(key) - 1
                    menu.index = index
                    await confirm_selection(menu)
                elif key in _ENTER_KEYS:
                    await confirm_selection(menu)
                else:
                    # 临时诊断：记录未命中方向键分支的按键与菜单状态，便于定位
                    print(
                        f"[debug] menu-active={printer.pending_menu is not None} key={key!r}",
                        file=sys.stderr,
                        flush=True,
                    )
                # 其余按键在菜单模式下忽略
                continue

            # 普通聊天输入：回车返回已输入内容
            line = chat_input.handle_key(key)
            if line is not None:
                content = line.strip()
                if content:
                    await client.send_command(
                        "session.send_message",
                        {"session_id": session_id, "content": content},
                    )
                # 回到输入下一条消息的提示
                print("> ", end="", flush=True)

        await client.send_command("session.close", {"session_id": session_id})
    except IpcError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    finally:
        loop_task.cancel()
        try:
            await loop_task
        except asyncio.CancelledError:
            pass
        await client.close()
    return 0


# 执行 kama chat 命令；workspace 缺省取当前目录，可用 --workspace 覆盖
def cmd_chat(config: KamaConfig, workspace: str | None = None) -> None:
    global _VT_ENABLED
    _VT_ENABLED = _enable_vt()  # 让方向键重绘在 Windows 控制台也能显示 ANSI 转义
    try:
        exit_code = asyncio.run(_chat_async(config, workspace))
    except KeyboardInterrupt:
        sys.exit(130)
    sys.exit(exit_code)
