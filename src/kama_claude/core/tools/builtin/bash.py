"""
命令执行工具。

职责：允许 Agent 在权限控制下运行受时限约束的本地 shell 命令。
架构位置：位于 Agent 能力执行层，由 AgentLoop 调用，并受工具注册、权限和外部协议约束。
主要流程：解析 shell（优先真实 bash），校验命令和超时，创建子进程并收集输出，
          将退出码、超时或异常转换为 ToolResult。

设计不变量：
    找不到 bash 时行为与「从未引入 shell 解析」完全一致 ——
    create_subprocess_shell（Windows = cmd.exe，POSIX = /bin/sh）。
    这保证旧会话 / 未装 Git Bash 的机器零行为变化。
"""

from __future__ import annotations

import asyncio
import locale
import os
import shutil
import signal
import stat
import subprocess
import sys
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

from kama_claude.core.tools.base import BaseTool, ToolResult
from kama_claude.core.tools.workspace import resolve_workspace_path

_MAX_OUTPUT_BYTES = 64 * 1024  # 64 KB
_DEFAULT_TIMEOUT = 60
_WORKSPACE_SNAPSHOT_IGNORED_DIRS = frozenset(
    {
        ".git",
        ".venv",
        "__pycache__",
        ".pytest_cache",
        ".mypy_cache",
        ".ruff_cache",
        ".eval_sessions",
    }
)

# daemon 自身以 CREATE_NO_WINDOW | DETACHED_PROCESS 启动、没有控制台；子进程若不带
# CREATE_NO_WINDOW，Windows 会为控制台程序（bash/cmd）新分配一个可见窗口 ——
# 表现为每次执行 bash 都闪一个 cmd 窗。该标志让 console 照常分配但不显示窗口。
_CHILD_CREATION_FLAGS = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0


# 定位一个真实的 POSIX bash；找不到返回 None（回退系统 shell）
def _resolve_bash() -> Path | None:
    """解析顺序：PATH 上的 bash（排除 Windows System32/WindowsApps 启动器，其路径语义完全不同）
    → 由 git.exe 反推同仓 bash → Windows 常见安装位兜底。"""
    found = shutil.which("bash")
    # WindowsApps\\bash.exe 也是系统兼容别名；不能只排除旧版 System32 路径，
    # 否则会把 Git Bash 语义误切到系统 shim，Windows 路径与 UTF-16 控制台输出都会失真。
    if found and not any(marker in found.lower() for marker in ("system32", "windowsapps")):
        return Path(found)
    git = shutil.which("git")
    if git:
        git_root = Path(git).parent.parent
        for rel in ("bin/bash.exe", "usr/bin/bash.exe"):
            candidate = git_root / rel
            if candidate.is_file():
                return candidate
    for base in (os.environ.get("ProgramFiles"), os.environ.get("ProgramFiles(x86)")):
        if base:
            candidate = Path(base) / "Git" / "bin" / "bash.exe"
            if candidate.is_file():
                return candidate
    return None


# Windows ANSI 代码页（中文系统 = cp936）；其余平台退回 locale 推断
def _local_encoding() -> str:
    """不能用 locale.getpreferredencoding(False)：进程开了 UTF-8 模式
    （PYTHONUTF8=1，常见于受控环境）时它会返回 utf-8，失去「本地编码」含义。
    cmd.exe 的输出恒为控制台 ANSI 代码页，mbcs 才是它的稳定名字。"""
    return "mbcs" if sys.platform == "win32" else locale.getpreferredencoding(False)


# 解码子进程输出：首选编码由实际使用的 shell 决定，失败退回另一种，最后保底替换
def _decode_output(data: bytes, *, prefer_local: bool) -> str:
    """cmd.exe 恒以本地 ANSI 代码页输出（中文 Windows = cp936），须本地编码优先；
    Git Bash 生态输出 UTF-8，须 UTF-8 优先。
    注意不能只靠「先试 UTF-8」：部分 GBK 串恰好是合法 UTF-8，
    会静默解成另一种乱码（希腊字母），所以选择权必须交给发起方。"""
    first = _local_encoding() if prefer_local else "utf-8"
    second = "utf-8" if prefer_local else _local_encoding()
    try:
        return data.decode(first)
    except UnicodeDecodeError:
        try:
            return data.decode(second)
        except UnicodeDecodeError:
            return data.decode(first, errors="replace")


# 终止 Bash 及其后代进程，并等待句柄回收，避免取消后子进程继续修改 workspace
async def _terminate_process_tree(proc: asyncio.subprocess.Process) -> None:
    """Windows 使用 taskkill /T；POSIX 使用独立进程组，最后回收 asyncio 进程句柄。"""
    if proc.returncode is not None:
        return
    if sys.platform == "win32":
        await asyncio.to_thread(
            subprocess.run,
            ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
            check=False,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    else:
        try:
            os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
        except (OSError, ProcessLookupError):
            pass
    if proc.returncode is None:
        try:
            proc.kill()
        except ProcessLookupError:
            pass
    await proc.communicate()


# 对绑定 workspace 的文件元信息取快照；跳过版本库与常见运行缓存以控制每次 Bash 的扫描量
def _snapshot_workspace(workspace: Path | None) -> dict[str, tuple[int, int, int, int]] | None:
    if workspace is None or not workspace.is_dir():
        return None
    snapshot: dict[str, tuple[int, int, int, int]] = {}
    try:
        for current, directories, filenames in os.walk(workspace, followlinks=False):
            current_path = Path(current)
            directories[:] = [
                name
                for name in directories
                if name not in _WORKSPACE_SNAPSHOT_IGNORED_DIRS
                and not (current_path / name).is_symlink()
            ]
            for name in filenames:
                path = current_path / name
                try:
                    info = path.stat(follow_symlinks=False)
                except OSError:
                    return None
                if not stat.S_ISREG(info.st_mode):
                    continue
                relative = path.relative_to(workspace).as_posix()
                snapshot[relative] = (
                    info.st_size,
                    info.st_mtime_ns,
                    info.st_mode,
                    info.st_ino,
                )
    except OSError:
        return None
    return snapshot


# 用调用前后的文件状态差异返回 workspace 相对路径，不从 shell 命令文本推测副作用
def _changed_workspace_files(
    before: dict[str, tuple[int, int, int, int]] | None,
    after: dict[str, tuple[int, int, int, int]] | None,
) -> list[str] | None:
    if before is None or after is None:
        return None
    return sorted(
        path for path in before.keys() | after.keys() if before.get(path) != after.get(path)
    )


class BashParams(BaseModel):
    """校验命令执行工具的命令文本和超时参数。"""

    model_config = ConfigDict(extra="ignore")
    command: str
    timeout: int = Field(default=_DEFAULT_TIMEOUT, ge=1, le=120)
    cwd: str | None = Field(
        default=None,
        description=(
            "Optional working directory; when a workspace is bound it must remain inside it."
        ),
    )


class BashTool(BaseTool):
    """在权限和超时约束下执行本地 shell 命令。"""

    params_model = BashParams
    name = "bash"
    description = (
        "Execute a shell command and return its output (stdout + stderr combined). "
        "Runs under POSIX bash when available (including Git Bash on Windows), "
        "so pipes, $((...)), heredocs and coreutils like tail/pwd work; "
        "pipeline exit status includes failures from every stage under bash; "
        "falls back to cmd.exe on Windows or /bin/sh elsewhere. "
        "The command starts in the session workspace; use the structured cwd parameter "
        "for a different directory inside that workspace. "
        "Non-interactive only — commands requiring user input will hang and time out. "
        "Prefer short, focused commands. Output is truncated at 64 KB."
    )
    input_schema: dict[str, object] = {
        "type": "object",
        "properties": {
            "command": {
                "type": "string",
                "description": "Shell command to execute.",
            },
            "timeout": {
                "type": "integer",
                "description": f"Maximum seconds to wait (default {_DEFAULT_TIMEOUT}, max 120).",
            },
            "cwd": {
                "type": ["string", "null"],
                "description": (
                    "Optional working directory. With a bound workspace, the resolved "
                    "directory must stay inside it (including symlink resolution)."
                ),
            },
        },
        "required": ["command"],
    }

    # workspace 为会话绑定的命令执行目录；None 表示维持 daemon cwd 的既有语义。
    def __init__(
        self,
        workspace: Path | None = None,
    ) -> None:
        self._workspace = workspace
        # 构造时解析一次；None 表示回退系统 shell（Windows = cmd.exe，POSIX = /bin/sh）
        self._bash = _resolve_bash()

    # 在子进程中执行 shell 命令，合并 stdout/stderr，超时或非零退出码时返回错误
    async def invoke(self, params: dict[str, object]) -> ToolResult:
        p = BashParams.model_validate(params)
        command = p.command
        timeout = p.timeout
        execution_cwd = self._workspace
        if p.cwd is not None:
            if self._workspace is None:
                execution_cwd = Path(p.cwd).expanduser()
            else:
                execution_cwd = resolve_workspace_path(
                    p.cwd, self._workspace, base=self._workspace
                )
                if execution_cwd is None or not execution_cwd.is_dir():
                    return ToolResult(
                        content=(
                            "cwd must resolve to an existing directory inside the session workspace"
                        ),
                        is_error=True,
                        error_type="permission_denied",
                    )

        proc: asyncio.subprocess.Process | None = None
        workspace_before = _snapshot_workspace(self._workspace)
        try:
            if self._bash is not None:
                # bash -c：与工具名、模型习惯一致 —— POSIX 语法（/d/ 路径、tail、
                # pwd、heredoc）全部可用。argv 列表传参，不受空格/引号影响。
                # PYTHONUTF8=1 让 python 子进程在管道下也输出 UTF-8，与解码策略一致。
                if sys.platform != "win32":
                    # POSIX 下创建独立进程组，便于取消时一次回收整个 shell 子树。
                    proc = await asyncio.create_subprocess_exec(
                        str(self._bash),
                        "-o",
                        "pipefail",
                        "-c",
                        command,
                        stdout=asyncio.subprocess.PIPE,
                        stderr=asyncio.subprocess.STDOUT,
                        cwd=execution_cwd,
                        env={**os.environ, "PYTHONUTF8": "1"},
                        start_new_session=True,
                    )
                else:
                    proc = await asyncio.create_subprocess_exec(
                        str(self._bash),
                        "-o",
                        "pipefail",
                        "-c",
                        command,
                        stdout=asyncio.subprocess.PIPE,
                        stderr=asyncio.subprocess.STDOUT,
                        cwd=execution_cwd,
                        env={**os.environ, "PYTHONUTF8": "1"},
                        creationflags=_CHILD_CREATION_FLAGS,
                    )
            else:
                if sys.platform != "win32":
                    proc = await asyncio.create_subprocess_shell(
                        command,
                        stdout=asyncio.subprocess.PIPE,
                        stderr=asyncio.subprocess.STDOUT,
                        cwd=execution_cwd,
                        start_new_session=True,
                    )
                else:
                    proc = await asyncio.create_subprocess_shell(
                        command,
                        stdout=asyncio.subprocess.PIPE,
                        stderr=asyncio.subprocess.STDOUT,
                        cwd=execution_cwd,
                        creationflags=_CHILD_CREATION_FLAGS,
                    )
            try:
                stdout_bytes, _ = await asyncio.wait_for(
                    proc.communicate(), timeout=timeout
                )
            except TimeoutError:
                await _terminate_process_tree(proc)
                workspace_changes = _changed_workspace_files(
                    workspace_before, _snapshot_workspace(self._workspace)
                )
                return ToolResult(
                    content=f"[timeout after {timeout}s]",
                    is_error=True,
                    error_type="timeout",
                    workspace_changes=workspace_changes,
                )
        except asyncio.CancelledError:
            if proc is not None:
                await _terminate_process_tree(proc)
            raise
        except Exception as exc:
            return ToolResult(content=str(exc), is_error=True, error_type="runtime_error")

        # 真实 bash 输出 UTF-8；本地编码优先仅适用于 cmd.exe 回退
        output = _decode_output(
            stdout_bytes,
            prefer_local=self._bash is None,
        )
        truncated = len(stdout_bytes) > _MAX_OUTPUT_BYTES
        if truncated:
            output = output[:_MAX_OUTPUT_BYTES] + "\n[truncated]"

        returncode = proc.returncode or 0
        workspace_changes = _changed_workspace_files(
            workspace_before, _snapshot_workspace(self._workspace)
        )
        if returncode != 0:
            return ToolResult(
                content=f"[exit {returncode}]\n{output}",
                is_error=True,
                error_type="runtime_error",
                exit_code=returncode,
                workspace_changes=workspace_changes,
            )
        return ToolResult(
            content=output or "[no output]",
            exit_code=returncode,
            workspace_changes=workspace_changes,
        )
