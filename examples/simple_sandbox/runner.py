"""Linux 侧的单次作业执行器，使用 systemd 管资源，使用 Bubblewrap 管隔离。"""

from __future__ import annotations

import asyncio
import base64
import json
import os
import stat
import sys
import tempfile
from contextlib import suppress
from pathlib import Path
from typing import BinaryIO, Literal, TypedDict

INPUT_BYTES = 16 * 1024**2
OUTPUT_BYTES = 8 * 1024**2
LOG_BYTES = 12_000
REQUEST_BYTES = 4 * ((INPUT_BYTES + 2) // 3) + 512 * 1024
REPLY_BYTES = 4 * ((OUTPUT_BYTES + 2) // 3) + 128 * 1024
_MEMORY_BYTES = 384 * 1024**2
_TASKS_MAX = 64

JobStatus = Literal["ok", "failed", "timeout", "cancelled", "setup_error", "input_error", "artifact_error", "busy"]


class JobRequest(TypedDict):
    """宿主核准的输入包，文件内容以 Base64 跨 WSL 的标准流传输。"""

    runtime: Literal["python", "sh"]
    script: str
    inputs: dict[str, str]
    outputs: list[str]
    timeout: int


class JobReply(TypedDict, total=False):
    """执行器的可信结果。脚本输出只能进入日志字段与指定产物。"""

    status: JobStatus
    exit_code: int
    output: str
    error: str
    files: dict[str, str]


# 用户级 systemd 若没有控制器委派，仍可能接受资源配置。进入沙箱前核对实际限制。
_CHECK_SCOPE = """
import os, sys
from pathlib import Path

membership = Path("/proc/self/cgroup").read_text().strip()
if not membership.startswith("0::/"):
    sys.exit("需要统一的 cgroup v2")
scope = Path("/sys/fs/cgroup") / membership[4:]
try:
    memory = (scope / "memory.max").read_text().strip()
    tasks = (scope / "pids.max").read_text().strip()
    quota, period = (scope / "cpu.max").read_text().split()
except OSError:
    sys.exit("systemd 用户作用域缺少 memory、pids 或 cpu 控制器")
if (memory, tasks) != tuple(sys.argv[1:3]) or quota != period:
    sys.exit("systemd 用户作用域未应用沙箱的资源上限")
os.execv(sys.argv[3], sys.argv[3:])
"""


def read_file(path: Path, remaining: int) -> bytes:
    """只读取普通文件，避免把符号链接或特殊文件当作可传输字节。"""
    info = path.lstat()
    is_reparse_point = getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    if not stat.S_ISREG(info.st_mode) or is_reparse_point:
        raise ValueError(f"只支持普通文件：{path.name}")
    if info.st_size > remaining:
        raise ValueError(f"文件超出剩余容量：{path.name}")
    # Linux 使用 O_NOFOLLOW，将文件打开和拒绝末级链接合为一次操作。
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
    with os.fdopen(os.open(path, flags), "rb") as stream:
        data = stream.read(remaining + 1)
    if len(data) > remaining:
        raise ValueError(f"文件超出剩余容量：{path.name}")
    return data


async def read_tail(stream: asyncio.StreamReader, limit: int = LOG_BYTES) -> bytes:
    """持续排空管道，只保存最后一段日志，避免刷屏撑满内存或临时目录。"""
    tail = bytearray()
    while chunk := await stream.read(8192):
        tail.extend(chunk)
        del tail[:-limit]
    return bytes(tail)


def _command(stage: Path, runtime: Literal["python", "sh"], timeout: int, scope: str) -> list[str]:
    entry = ["/usr/bin/python3", "-u", "/entry"] if runtime == "python" else ["/bin/sh", "/entry"]
    # scope 继承执行器的管道，且由 systemd 在断连时继续执行硬时限。
    return [
        "/usr/bin/systemd-run", "--user", "--scope", "--quiet", "--collect", "--expand-environment=no",
        f"--unit={scope}",
        f"--property=MemoryMax={_MEMORY_BYTES}", f"--property=TasksMax={_TASKS_MAX}",
        "--property=CPUQuota=100%", f"--property=RuntimeMaxSec={timeout + 2}s", "--property=TimeoutStopSec=1s",
        "/usr/bin/python3", "-c", _CHECK_SCOPE, str(_MEMORY_BYTES), str(_TASKS_MAX),
        "/usr/bin/bwrap", "--unshare-all", "--unshare-user", "--disable-userns",
        "--die-with-parent", "--as-pid-1", "--new-session", "--cap-drop", "ALL", "--clearenv",
        "--ro-bind", "/usr", "/usr",
        "--symlink", "usr/bin", "/bin", "--symlink", "usr/lib", "/lib", "--symlink", "usr/lib64", "/lib64",
        "--proc", "/proc", "--dev", "/dev",
        "--ro-bind", str(stage / "in"), "/in", "--ro-bind", str(stage / "entry"), "/entry",
        "--bind", str(stage / "out"), "/out",
        "--size", "16777216", "--tmpfs", "/tmp", "--size", "134217728", "--tmpfs", "/work",
        "--setenv", "PATH", "/usr/bin:/bin:/usr/local/bin", "--setenv", "HOME", "/tmp",
        "--setenv", "LANG", "C.UTF-8", "--chdir", "/work",
        # stdout 保留给 bwrap 的结构化退出信息，用户脚本的两个输出流统一收作日志。
        "--json-status-fd", "1", "--", "/bin/sh", "-c", 'exec "$@" >&2', "sandbox", *entry,
    ]


async def _stop_scope(scope: str) -> None:
    """停止本次作业的 cgroup。进程已退出时，systemd 可能已经清理该 scope。"""
    stop = await asyncio.create_subprocess_exec(
        "/usr/bin/systemctl", "--user", "stop", scope, stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL,
    )
    try:
        await asyncio.wait_for(stop.wait(), timeout=3)
    except TimeoutError:
        with suppress(ProcessLookupError):
            stop.kill()
        await stop.wait()


async def _execute(stage: Path, runtime: Literal["python", "sh"], timeout: int, control: BinaryIO) -> JobReply:
    loop = asyncio.get_running_loop()
    disconnected = asyncio.Event()
    # 宿主送完一帧后保持 stdin 打开。管道关闭即取消当前作业。
    loop.add_reader(control.fileno(), disconnected.set)
    scope = f"{stage.name}.scope"
    try:
        process = await asyncio.create_subprocess_exec(
            *_command(stage, runtime, timeout, scope), stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
        )
        assert process.stdout is not None and process.stderr is not None
        results = asyncio.gather(process.wait(), read_tail(process.stdout, 4096), read_tail(process.stderr))
        cancel = asyncio.create_task(disconnected.wait())
        try:
            done, _ = await asyncio.wait((results, cancel), timeout=timeout, return_when=asyncio.FIRST_COMPLETED)
            if results not in done:
                # 作业可能还在创建作用域。先终止本次启动进程，再让 systemd 回收整个作业组。
                with suppress(ProcessLookupError):
                    process.kill()
                await _stop_scope(scope)
                _, _, log = await results
                return {
                    "status": "cancelled" if cancel in done else "timeout",
                    "output": log.decode("utf-8", "replace"),
                }
            _, markers, log = await results
        finally:
            cancel.cancel()
    finally:
        loop.remove_reader(control.fileno())

    output = log.decode("utf-8", "replace")
    events = [json.loads(line) for line in markers.splitlines()]
    for event in reversed(events):
        if "exit-code" in event:
            code = event["exit-code"]
            return {"status": "ok" if code == 0 else "failed", "exit_code": code, "output": output}
    if any("child-pid" in event for event in events):
        return {"status": "failed", "output": output, "error": "沙箱进程未能返回退出码，可能触及资源限制。"}
    return {"status": "setup_error", "output": output, "error": "无法启动隔离进程，请检查 Bubblewrap 和 systemd。"}


def _collect_outputs(output_dir: Path, names: list[str]) -> dict[str, str]:
    remaining = OUTPUT_BYTES
    files = {}
    for name in names:
        data = read_file(output_dir / name, remaining)
        remaining -= len(data)
        files[name] = base64.b64encode(data).decode("ascii")
    return files


def _run_job(job: JobRequest, control: BinaryIO) -> JobReply:
    # systemd 的 Linux 用户运行目录位于 tmpfs，作业内的 /out 写入也受 cgroup 内存约束。
    runtime_dir = Path("/run/user") / str(os.getuid())
    with tempfile.TemporaryDirectory(prefix="local-sandbox-", dir=runtime_dir) as directory:
        stage = Path(directory)
        (stage / "in").mkdir()
        (stage / "out").mkdir()
        for name, data in job["inputs"].items():
            (stage / "in" / name).write_bytes(base64.b64decode(data))
        (stage / "entry").write_bytes(job["script"].replace("\r\n", "\n").encode("utf-8"))
        result = asyncio.run(_execute(stage, job["runtime"], job["timeout"], control))
        if result["status"] == "ok":
            try:
                result["files"] = _collect_outputs(stage / "out", job["outputs"])
            except FileNotFoundError as error:
                result.update(status="artifact_error", error=f"脚本没有生成声明的产物：{Path(error.filename).name}")
            except (OSError, ValueError) as error:
                result.update(status="artifact_error", error=str(error))
        return result


def main() -> None:
    """读取宿主的输入包，清理 Linux 暂存区后返回结果。"""
    control = sys.stdin.buffer
    frame = control.readline(REQUEST_BYTES + 1)
    if not frame:
        return
    try:
        if len(frame) > REQUEST_BYTES or not frame.endswith(b"\n"):
            raise ValueError("沙箱输入包不完整或超出容量")
        request: JobRequest = json.loads(frame)
        reply = _run_job(request, control)
    except (OSError, ValueError) as error:
        reply = {"status": "setup_error", "error": str(error)}
    print(json.dumps(reply), flush=True)


if __name__ == "__main__":
    main()
