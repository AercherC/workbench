"""给 Agent 提供一次性、离线的 Python 和 Shell 作业。"""

from __future__ import annotations

import argparse
import asyncio
import base64
import json
import os
import re
import sys
import tempfile
import uuid
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Literal

import anyio
from mcp.server.fastmcp import FastMCP
from pydantic import BaseModel, Field
from runner import (
    INPUT_BYTES,
    LOG_BYTES,
    OUTPUT_BYTES,
    REPLY_BYTES,
    JobReply,
    JobRequest,
    JobStatus,
    read_file,
    read_tail,
)

_FILE_NAME = re.compile(r"[\w][\w .-]{0,127}")
_DEVICES = {
    "AUX", "CON", "NUL", "PRN",
    *(prefix + digit for prefix in ("COM", "LPT") for digit in "123456789¹²³"),
}
_RUNNER = Path(__file__).with_name("runner.py")


class SandboxJob(BaseModel):
    """单次任务。输入和产物只接受单层文件名，目录可以先打成归档交给脚本解包。"""

    runtime: Literal["python", "sh"] = Field(description="沙箱内的 Linux 解释器")
    script: str = Field(min_length=1, max_length=32_000, description="要在沙箱内运行的脚本")
    inputs: list[str] = Field(default_factory=list, max_length=16, description="从授权输入目录复制到 /in 的文件名")
    outputs: list[str] = Field(default_factory=list, max_length=16, description="成功后从 /out 带回的文件名")


class SandboxResult(BaseModel):
    """每个作业独立返回结果与持久化产物路径。"""

    job_id: str
    status: JobStatus
    exit_code: int | None = None
    output: str = ""
    error: str | None = None
    artifacts: list[str] = Field(default_factory=list)


class BatchResult(BaseModel):
    """按请求顺序返回作业结果，完成顺序可不同。"""

    jobs: list[SandboxResult]


@dataclass(frozen=True)
class SandboxSettings:
    """操作者指定的文件权限、WSL 发行版和调度预算。"""

    input_dir: Path
    output_dir: Path
    wsl_distro: str | None
    parallelism: int = 2
    timeout: int = 60
    queue_timeout: int = 10


def _validate_names(names: list[str]) -> None:
    normalized = {name.casefold() for name in names}
    if len(normalized) != len(names):
        raise ValueError("输入或产物文件名重复。")
    for name in names:
        if (
            not _FILE_NAME.fullmatch(name)
            or name.endswith((".", " "))
            or name.split(".", 1)[0].rstrip().upper() in _DEVICES
        ):
            raise ValueError("文件名须为单层名称，可包含文字、数字、空格、点、下划线和连字符。")


def _package(job: SandboxJob, settings: SandboxSettings) -> bytes:
    _validate_names(job.inputs)
    _validate_names(job.outputs)
    request: JobRequest = {
        "runtime": job.runtime, "script": job.script, "inputs": {}, "outputs": job.outputs,
        "timeout": settings.timeout,
    }
    remaining = INPUT_BYTES
    for name in job.inputs:
        data = read_file(settings.input_dir / name, remaining)
        remaining -= len(data)
        request["inputs"][name] = base64.b64encode(data).decode("ascii")
    return (json.dumps(request) + "\n").encode("ascii")


def _save_outputs(root: Path, job_id: str, names: list[str], files: dict[str, str]) -> list[str]:
    if set(files) != set(names):
        raise ValueError("执行器返回的产物和申请的文件名不一致。")
    if not names:
        return []
    destination = root / job_id
    remaining = OUTPUT_BYTES
    # 全部文件写好后一起发布，避免写入中断时留下半份结果。
    with tempfile.TemporaryDirectory(prefix=".sandbox-", dir=root) as directory:
        stage = Path(directory)
        for name in names:
            data = base64.b64decode(files[name], validate=True)
            remaining -= len(data)
            if remaining < 0:
                raise ValueError("产物超过容量上限。")
            (stage / name).write_bytes(data)
        stage.rename(destination)
    return [str(destination / name) for name in names]


def _runner_command(wsl_distro: str | None) -> list[str]:
    if wsl_distro is None:
        return ["/usr/bin/python3", "-u", str(_RUNNER)]
    # 只把受信的执行器代码交给 WSL。作业数据走 stdin，也无需把 Windows 路径传给 Linux。
    wsl = Path(os.environ.get("SystemRoot", "C:/Windows")) / "System32" / "wsl.exe"
    return [
        str(wsl), "--distribution", wsl_distro, "--exec", "/usr/bin/python3", "-u", "-c",
        "import base64,sys;exec(compile(base64.b64decode(sys.argv[1]),'sandbox_runner.py','exec'))",
        base64.b64encode(_RUNNER.read_bytes()).decode("ascii"),
    ]


async def _call_runner(command: list[str], payload: bytes, timeout: int) -> JobReply:
    process = await asyncio.create_subprocess_exec(
        *command, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    assert process.stdin is not None and process.stdout is not None and process.stderr is not None
    diagnostics = asyncio.create_task(read_tail(process.stderr))
    frame = b""
    try:
        # 留出 WSL 冷启动和结果传输时间，作业时限由 Linux 独立执行。
        async with asyncio.timeout(timeout + 20):
            # 启动失败可能先关掉输入管道，仍需读取 WSL 的诊断。
            with suppress(BrokenPipeError, ConnectionResetError):
                process.stdin.write(payload)
                await process.stdin.drain()
            frame = await read_tail(process.stdout, REPLY_BYTES)
            await process.wait()
    except TimeoutError:
        return {"status": "setup_error", "error": "等待 Linux 执行器回包超时。"}
    finally:
        with anyio.CancelScope(shield=True):
            process.stdin.close()
            with anyio.move_on_after(5):
                await process.wait()
            if process.returncode is None:
                # 通道异常时回收本次启动器。Linux 侧的 systemd 作业仍有独立硬时限。
                with suppress(ProcessLookupError):
                    process.kill()
                await process.wait()
            if not diagnostics.done():
                diagnostics.cancel()
                with suppress(asyncio.CancelledError):
                    await diagnostics
    if frame and process.returncode == 0:
        try:
            reply: JobReply = json.loads(frame)
            return reply
        except ValueError:
            pass  # WSL 的启动失败文本也可能经 stdout 返回。
    raw = frame[-LOG_BYTES:] or (b"" if diagnostics.cancelled() else diagnostics.result())
    # WSL 的启动诊断在部分 Windows 版本使用 UTF-16LE。
    encoding = "utf-16-le" if b"\x00" in raw else "utf-8"
    return {
        "status": "setup_error",
        "output": raw.decode(encoding, "replace").strip(),
        "error": "Linux 执行器未能启动或提前退出，请检查发行版名称和启动配置。",
    }


def create_server(settings: SandboxSettings) -> FastMCP:
    """创建面向单个可信 Agent 实例的 stdio 服务，槽位由所有调用共享。"""
    server = FastMCP("local-sandbox", log_level="WARNING")
    command = _runner_command(settings.wsl_distro)
    slots = asyncio.Semaphore(settings.parallelism)

    async def run(job: SandboxJob) -> SandboxResult:
        job_id = uuid.uuid4().hex
        try:
            async with asyncio.timeout(settings.queue_timeout):
                await slots.acquire()
        except TimeoutError:
            return SandboxResult(job_id=job_id, status="busy", error="沙箱槽位已满，等待超时。")
        try:
            try:
                payload = await anyio.to_thread.run_sync(_package, job, settings)
            except FileNotFoundError as error:
                return SandboxResult(
                    job_id=job_id, status="input_error", error=f"找不到输入文件：{Path(error.filename).name}",
                )
            except (OSError, ValueError) as error:
                return SandboxResult(job_id=job_id, status="input_error", error=str(error))
            try:
                reply = await _call_runner(command, payload, settings.timeout)
            except (OSError, ValueError) as error:
                return SandboxResult(job_id=job_id, status="setup_error", error=str(error))
            result = SandboxResult(job_id=job_id, **{key: value for key, value in reply.items() if key != "files"})
            if result.status == "ok":
                try:
                    result.artifacts = await anyio.to_thread.run_sync(
                        _save_outputs, settings.output_dir, job_id, job.outputs, reply.get("files", {}),
                    )
                except (OSError, ValueError) as error:
                    result.status, result.error = "artifact_error", str(error)
            return result
        finally:
            slots.release()

    @server.tool()
    async def sandbox_run(jobs: Annotated[list[SandboxJob], Field(min_length=1, max_length=4)]) -> BatchResult:
        """隔离运行 Python/Shell 脚本，例如处理文件、运行测试或生成报告。独立任务可同时提交。"""
        return BatchResult(jobs=await asyncio.gather(*(run(job) for job in jobs)))

    return server


def main() -> None:
    """从受信配置读取入站和出站目录，然后注册 MCP stdio 工具。"""
    parser = argparse.ArgumentParser(description="在独立的临时沙箱运行 Agent 作业。")
    parser.add_argument("--input-dir", type=Path, required=True, help="允许导入的本机文件目录")
    parser.add_argument("--output-dir", type=Path, required=True, help="存放成功作业产物的目录")
    parser.add_argument("--wsl-distro", help="Windows 使用的 Ubuntu WSL2 发行版名称")
    parser.add_argument("--parallelism", type=int, choices=range(1, 5), default=2, help="同时运行的作业数")
    parser.add_argument("--timeout", type=int, default=60, help="每个作业的硬时限，单位为秒")
    parser.add_argument("--queue-timeout", type=int, default=10, help="等待并发槽位的时限，单位为秒")
    args = parser.parse_args()
    if sys.platform not in {"win32", "linux"}:
        parser.error("该示例支持 Ubuntu Linux 或 Windows 上的 Ubuntu WSL2。")
    if sys.platform == "win32" and not args.wsl_distro:
        parser.error("Windows 上请用 --wsl-distro 指定 Ubuntu WSL2 发行版。")
    if not 1 <= args.timeout <= 120 or not 1 <= args.queue_timeout <= 60:
        parser.error("--timeout 取 1 至 120 秒，--queue-timeout 取 1 至 60 秒。")
    input_dir, output_dir = args.input_dir.resolve(), args.output_dir.resolve()
    if not input_dir.is_dir():
        parser.error("--input-dir 必须指向已存在的目录。")
    output_dir.mkdir(parents=True, exist_ok=True)
    settings = SandboxSettings(input_dir, output_dir, args.wsl_distro, args.parallelism, args.timeout, args.queue_timeout)
    create_server(settings).run(transport="stdio")


if __name__ == "__main__":
    main()
