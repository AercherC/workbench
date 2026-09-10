from __future__ import annotations

import asyncio
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

from kama_claude.core.config import KamaConfig

_PID_FILE = Path.home() / ".kama" / "kama-core.pid"
# daemon 启动阶段的 stdout/stderr 落点：启动失败时回显给用户，避免"started 却连不上"的无头案
_STARTUP_LOG = Path.home() / ".kama" / "kama-core.startup.log"
_STARTUP_TIMEOUT_S = 10.0
_STARTUP_POLL_S = 0.2


# 尝试连接 daemon，成功则正常返回，失败则抛出 ConnectionRefusedError/OSError
async def _ping_check(config: KamaConfig) -> None:
    _r, w = await asyncio.open_connection(config.host, config.port)
    w.close()
    await w.wait_closed()


# 读取 PID 文件并确认进程存活，进程已消失则删除文件并返回 None
def _running_pid() -> int | None:
    if not _PID_FILE.exists():
        return None
    try:
        pid = int(_PID_FILE.read_text().strip())
    except ValueError:
        _PID_FILE.unlink(missing_ok=True)
        return None
    if _process_exists(pid):
        return pid
    _PID_FILE.unlink(missing_ok=True)
    return None


# 跨平台判断指定 PID 的进程是否存活。
# Windows 原生 Python 的 os.kill(pid, 0) 不受支持（signal 0 无意义，抛 WinError 87），
# 因此 Windows 上用 OpenProcess 探测，POSIX 上才用 os.kill(pid, 0)。
def _process_exists(pid: int) -> bool:
    if sys.platform == "win32":
        import ctypes

        # SYNCHRONIZE：不需要管理权限即可检查进程句柄是否存在
        h = ctypes.windll.kernel32.OpenProcess(0x00100000, False, pid)
        if not h:
            return False
        ctypes.windll.kernel32.CloseHandle(h)
        return True
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


# 打印 daemon 当前状态（running / not running）
def cmd_core_status(config: KamaConfig) -> None:
    try:
        asyncio.run(_ping_check(config))
        print(f"running  ({config.host}:{config.port})")
    except (ConnectionRefusedError, OSError):
        print("not running")


# 轮询等待 daemon 就绪：在超时窗口内反复尝试连接，成功即返回 True
def _wait_until_ready(config: KamaConfig, timeout_s: float = _STARTUP_TIMEOUT_S) -> bool:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        try:
            asyncio.run(_ping_check(config))
            return True
        except (ConnectionRefusedError, OSError):
            time.sleep(_STARTUP_POLL_S)
    return False


# 读取 daemon 启动日志尾部内容，作为启动失败的原因回显
def _read_startup_log(limit: int = 2000) -> str:
    try:
        text = _STARTUP_LOG.read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return ""
    return text[-limit:]


# 在后台启动 daemon，若已在运行则提示；启动失败时回显 daemon 真实报错并以非零码退出
def cmd_core_start(config: KamaConfig) -> None:
    try:
        asyncio.run(_ping_check(config))
        print(f"already running  ({config.host}:{config.port})")
        return
    except (ConnectionRefusedError, OSError):
        pass

    # 后台派生 daemon。关键点：Windows 上默认 start_new_session=True 只映射为
    # CREATE_NEW_PROCESS_GROUP，daemon 仍依附于父进程所在控制台/进程组，
    # 父进程（kama CLI）一退出，整个控制会话会把 daemon 一起带走，导致刚 start 完
    # 就被杀、status 立刻显示 not running。因此 Windows 需追加 DETACHED_PROCESS，
    # 让 daemon 与父进程控制台彻底脱离，才能真正后台常驻。
    creationflags = 0
    if sys.platform == "win32":
        creationflags = subprocess.CREATE_NO_WINDOW | subprocess.DETACHED_PROCESS

    # stdout/stderr 落到启动日志而非 DEVNULL：daemon 初始化一旦失败（例如缺
    # ANTHROPIC_API_KEY 时 make_provider 直接 SystemExit）会立刻退出，若丢弃输出，
    # 用户只能看到 "started" 随后 status 显示 "not running"，完全无从排查。
    _PID_FILE.parent.mkdir(parents=True, exist_ok=True)
    with open(_STARTUP_LOG, "wb") as log_file:
        proc = subprocess.Popen(
            [sys.executable, "-m", "kama_claude.core"],
            creationflags=creationflags,
            stdout=log_file,
            stderr=subprocess.STDOUT,
        )
    _PID_FILE.write_text(str(proc.pid))

    if _wait_until_ready(config):
        print(f"started  pid={proc.pid}  ({config.host}:{config.port})")
        return

    # 启动失败：回收 pid 文件，回显 daemon 的真实错误，便于直接定位
    _PID_FILE.unlink(missing_ok=True)
    print(f"failed to start daemon  pid={proc.pid}  ({config.host}:{config.port})", file=sys.stderr)
    print(f"startup log: {_STARTUP_LOG}", file=sys.stderr)
    detail = _read_startup_log()
    if detail:
        print("-" * 60, file=sys.stderr)
        print(detail, file=sys.stderr)
        print("-" * 60, file=sys.stderr)
    else:
        print("(daemon 未输出任何信息即退出)", file=sys.stderr)
    sys.exit(1)


# 向 daemon 发送 SIGTERM 停止进程，若未运行则提示
def cmd_core_stop(config: KamaConfig) -> None:
    pid = _running_pid()
    if pid is None:
        print("not running")
        return
    os.kill(pid, signal.SIGTERM)
    _PID_FILE.unlink(missing_ok=True)
    print(f"stopped  pid={pid}")

