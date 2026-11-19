"""通过实际 MCP 子进程检验示例的隔离、作业并发和回收。"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import uuid
from pathlib import Path

import pytest
from mcp import StdioServerParameters, types
from mcp.client.stdio import stdio_client
from mcp.shared.message import SessionMessage

from nanobot.agent.tools.mcp import connect_mcp_servers
from nanobot.agent.tools.registry import ToolRegistry
from nanobot.config.schema import MCPServerConfig

_BACKEND = os.getenv("NANOBOT_TEST_LOCAL_SANDBOX")
pytestmark = pytest.mark.skipif(
    not _BACKEND,
    reason="设置 NANOBOT_TEST_LOCAL_SANDBOX 为 Ubuntu WSL2 发行版名称或 native 来运行实际隔离测试。",
)
_SERVER = Path(__file__).resolve().parents[2] / "examples" / "simple_sandbox" / "server.py"
_TOOL = "mcp_local_sandbox_sandbox_run"


def _server_args(
    root: Path, *, timeout: int = 15, queue_timeout: int = 15, backend: str | None = _BACKEND,
) -> list[str]:
    """在独立输入及产物目录运行示例，使用实际安装的 Linux 环境。"""
    (root / "in").mkdir(exist_ok=True)
    args = [
        "-B", str(_SERVER), "--input-dir", str(root / "in"), "--output-dir", str(root / "out"),
        "--timeout", str(timeout), "--queue-timeout", str(queue_timeout),
    ]
    if backend != "native":
        assert backend
        args += ["--wsl-distro", backend]
    return args


async def _process_list() -> bytes:
    """从 Linux 侧查看测试作业的子进程是否实际退出。"""
    launch = [] if _BACKEND == "native" else ["wsl.exe", "--distribution", _BACKEND, "--exec"]
    process = await asyncio.create_subprocess_exec(
        *launch, "/usr/bin/ps", "-eo", "args", stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
    )
    stdout, _ = await process.communicate()
    assert process.returncode == 0
    return stdout


async def _connect(root: Path, *, timeout: int = 15, backend: str | None = _BACKEND):
    registry = ToolRegistry()
    config = MCPServerConfig.model_validate({
        "command": sys.executable, "args": _server_args(root, timeout=timeout, backend=backend),
        "enabledTools": ["sandbox_run"], "toolTimeout": 45,
    })
    connections = await connect_mcp_servers({"local_sandbox": config}, registry)
    assert registry.tool_names == [_TOOL]
    return registry, connections["local_sandbox"]


async def _run(registry: ToolRegistry, jobs: list[dict]) -> list[dict]:
    reply = await registry.execute(_TOOL, {"jobs": jobs})
    assert not getattr(reply, "is_error", False), reply
    return json.loads(str(reply))["jobs"]


@pytest.mark.asyncio
async def test_agent_runs_parallel_jobs_and_keeps_same_named_artifacts_separate(tmp_path):
    registry, connection = await _connect(tmp_path)
    name = "测试 数据.csv"
    source = tmp_path / "in" / name
    source.write_text("n\n2\n3\n", encoding="utf-8")
    script = """\
import csv, json, socket, time
from pathlib import Path
start = time.monotonic()
assert {name for _, name in socket.if_nameindex()} == {"lo"}
assert not Path("/mnt/c").exists()
source = next(Path("/in").iterdir())
try:
    source.write_text("should stay read-only")
except OSError:
    pass
else:
    raise AssertionError("input mount is writable")
with source.open() as stream:
    total = sum(int(row["n"]) for row in csv.DictReader(stream))
time.sleep(1.5)
Path("/out/report.json").write_text(json.dumps([LABEL, total, start, time.monotonic()]))
"""
    try:
        jobs = await _run(registry, [
            {"runtime": "python", "script": f"LABEL = {label!r}\n{script}",
             "inputs": [name], "outputs": ["report.json"]}
            for label in ("a", "b", "c")
        ])
        assert [job["status"] for job in jobs] == ["ok", "ok", "ok"], jobs
        paths = [Path(job["artifacts"][0]) for job in jobs]
        assert len({path.parent for path in paths}) == 3
        values = [json.loads(path.read_text(encoding="utf-8")) for path in paths]
        assert [row[:2] for row in values] == [["a", 5], ["b", 5], ["c", 5]]
        starts = sorted(values, key=lambda row: row[2])
        assert starts[1][2] < starts[0][3]
        assert starts[2][2] >= min(starts[0][3], starts[1][3])
        assert source.read_text(encoding="utf-8") == "n\n2\n3\n"
    finally:
        await connection.aclose()


@pytest.mark.asyncio
async def test_failure_statuses_and_safe_artifact_export(tmp_path):
    registry, connection = await _connect(tmp_path)
    try:
        jobs = await _run(registry, [
            {"runtime": "sh", "script": "echo ordinary failure\nexit 124"},
            {"runtime": "sh", "script": "echo never run", "inputs": ["../secret.txt"]},
            {"runtime": "sh", "script": "ln -s /entry /out/result.txt", "outputs": ["result.txt"]},
        ])
        assert [job["status"] for job in jobs] == ["failed", "input_error", "artifact_error"], jobs
        assert jobs[0]["exit_code"] == 124 and "ordinary failure" in jobs[0]["output"]
        assert all(not job["artifacts"] for job in jobs)
        assert not list((tmp_path / "out").iterdir())
    finally:
        await connection.aclose()


@pytest.mark.asyncio
@pytest.mark.skipif(sys.platform != "win32", reason="验证 WSL 启动错误的原始诊断。")
async def test_bad_wsl_distribution_returns_startup_diagnostic(tmp_path):
    name = f"missing-sandbox-{uuid.uuid4().hex}"
    registry, connection = await _connect(tmp_path, backend=name)
    try:
        (tmp_path / "in" / "data.txt").write_bytes(b"x" * 262_144)
        job, = await _run(registry, [{"runtime": "sh", "script": "echo should-not-run", "inputs": ["data.txt"]}])
        assert job["status"] == "setup_error", job
        assert "WSL_E_DISTRO_NOT_FOUND" in job["output"], job
        assert job["exit_code"] is None and not job["artifacts"]
    finally:
        await connection.aclose()


@pytest.mark.asyncio
async def test_timeout_retains_log_tail_and_cleans_child(tmp_path):
    registry, connection = await _connect(tmp_path, timeout=3)
    marker = f"local-sandbox-timeout-{uuid.uuid4().hex}"
    script = (
        "import subprocess, sys, time\n"
        f"subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)', {marker!r}])\n"
        "print('x' * 30000)\nprint('child-started', flush=True)\ntime.sleep(30)\n"
    )
    try:
        job, = await _run(registry, [{"runtime": "python", "script": script}])
        assert job["status"] == "timeout", job
        assert job["exit_code"] is None
        assert job["output"].endswith("child-started\n")
        assert len(job["output"]) <= 12_000
        assert marker.encode() not in await _process_list()
    finally:
        await connection.aclose()


@pytest.mark.asyncio
async def test_mcp_cancel_reaps_one_job_without_stopping_other_request(tmp_path):
    """以已知请求 ID 发送标准取消通知，验证取消会到达 Linux 作业。"""
    params = StdioServerParameters(command=sys.executable, args=_server_args(tmp_path, queue_timeout=1))
    marker = f"local-sandbox-cancel-{uuid.uuid4().hex}"
    other = f"local-sandbox-other-{uuid.uuid4().hex}"
    async with stdio_client(params) as (read, write), asyncio.timeout(45):
        async def send(method: str, params: dict, *, request_id: int | None = None):
            message = {"jsonrpc": "2.0", "method": method, "params": params}
            if request_id is not None:
                message["id"] = request_id
            await write.send(SessionMessage(message=types.JSONRPCMessage.model_validate(message)))

        async def receive_job(request_id: int) -> dict:
            while True:
                reply = (await read.receive()).message.root
                if isinstance(reply, types.JSONRPCResponse) and reply.id == request_id:
                    job, = reply.result["structuredContent"]["jobs"]
                    return job

        await send("initialize", {
            "protocolVersion": types.LATEST_PROTOCOL_VERSION, "capabilities": {},
            "clientInfo": {"name": "sandbox-test", "version": "1"},
        }, request_id=0)
        assert (await read.receive()).message.root.id == 0
        await send("notifications/initialized", {})

        script = (
            "import subprocess, sys, time\n"
            f"subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)', {marker!r}])\n"
            "time.sleep(30)\n"
        )
        await send("tools/call", {"name": "sandbox_run", "arguments": {
            "jobs": [{"runtime": "python", "script": script}],
        }}, request_id=1)
        await send("tools/call", {"name": "sandbox_run", "arguments": {
            "jobs": [{"runtime": "sh", "script": f"sh -c 'sleep 6; echo other-request' {other}"}],
        }}, request_id=2)
        async with asyncio.timeout(10):
            while True:
                processes = await _process_list()
                if marker.encode() in processes and other.encode() in processes:
                    break
                await asyncio.sleep(0.05)

        await send("tools/call", {"name": "sandbox_run", "arguments": {
            "jobs": [{"runtime": "sh", "script": "echo already-full"}],
        }}, request_id=3)
        assert (await receive_job(3))["status"] == "busy"
        await send("notifications/cancelled", {"requestId": 1})
        job = await receive_job(2)
        assert job["status"] == "ok" and job["output"].strip() == "other-request"
        assert marker.encode() not in await _process_list()
