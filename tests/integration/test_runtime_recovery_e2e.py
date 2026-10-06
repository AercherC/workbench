"""真实 daemon 进程级恢复矩阵。

职责：启动正式 `python -m kama_claude.core`，在四个执行边界注入硬崩溃，
再以新进程重连并验证 run_id、tool_use_id、ToolResult 和 run.finished 的恢复语义。
架构位置：测试层；使用确定性测试 Provider，不依赖外部 LLM/API 凭据。
"""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from tests.integration.test_d4_config_session_ipc import _send_recv

_REPO_ROOT = Path(__file__).resolve().parents[2]


# 生成隔离的 daemon 环境，测试 Provider 和 crash hook 仅由显式变量启用。
def _daemon_env(
    port: int,
    sessions_root: Path,
    *,
    crash_point: str | None = None,
    scenario: str | None = None,
) -> dict[str, str]:
    env = os.environ.copy()
    env.update(
        {
            "KAMA_PORT": str(port),
            "KAMA_SESSIONS_DIR": str(sessions_root),
            "KAMA_LOG_FILE": "",
            "KAMA_LOG_LEVEL": "WARNING",
            "KAMA_PERMISSION_MODE": "ask",
            "KAMA_PERMISSION_TIMEOUT_S": "0",
            "KAMA_TEST_LLM": "recovery",
            # 隔离用户级 policy.toml，避免开发机已有 always-allow 规则跳过审批阶段。
            "USERPROFILE": str(sessions_root),
            "HOME": str(sessions_root),
        }
    )
    if crash_point is None:
        env.pop("KAMA_TEST_CRASH_POINT", None)
    else:
        env["KAMA_TEST_CRASH_POINT"] = crash_point
    if scenario is None:
        env.pop("KAMA_TEST_RECOVERY_SCENARIO", None)
    else:
        env["KAMA_TEST_RECOVERY_SCENARIO"] = scenario
    return env


# 启动正式 daemon 入口并等待真实 TCP 监听就绪。
async def _start_daemon(
    port: int,
    sessions_root: Path,
    *,
    crash_point: str | None = None,
    scenario: str | None = None,
) -> subprocess.Popen[bytes]:
    proc = subprocess.Popen(
        [sys.executable, "-m", "kama_claude.core"],
        cwd=_REPO_ROOT,
        env=_daemon_env(
            port,
            sessions_root,
            crash_point=crash_point,
            scenario=scenario,
        ),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    deadline = time.monotonic() + 10.0
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            raise AssertionError(f"daemon exited during startup: rc={proc.returncode}")
        await asyncio.sleep(0.05)
        try:
            _reader, writer = await asyncio.open_connection("127.0.0.1", port)
        except (ConnectionRefusedError, OSError):
            continue
        await _close_writer(writer)
        return proc
    proc.kill()
    await asyncio.to_thread(proc.wait)
    raise AssertionError("daemon did not start within 10 seconds")


# 回收 daemon，测试失败时也不留下后台进程。
async def _stop_daemon(proc: subprocess.Popen[bytes]) -> None:
    if proc.poll() is not None:
        return
    proc.terminate()
    try:
        await asyncio.to_thread(proc.wait, timeout=5)
    except subprocess.TimeoutExpired:
        proc.kill()
        await asyncio.to_thread(proc.wait)


# 关闭可能因 daemon 硬退出而已被重置的 TCP 连接，避免清理异常掩盖测试断言。
async def _close_writer(writer: asyncio.StreamWriter) -> None:
    writer.close()
    try:
        await writer.wait_closed()
    except (ConnectionResetError, BrokenPipeError, OSError):
        pass


# 等待 run_state 出现目标执行阶段，避免用固定 sleep 猜测进程时序。
async def _wait_for_phase(
    checkpoint: Path,
    phase: str,
    *,
    timeout_s: float = 10.0,
) -> dict[str, object]:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if checkpoint.is_file():
            try:
                raw = json.loads(checkpoint.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                raw = None
            if isinstance(raw, dict) and raw.get("execution_phase") == phase:
                return raw
        await asyncio.sleep(0.05)
    raise AssertionError(f"run_state did not reach phase={phase}: {checkpoint}")


# 等待事件文件写入唯一 run.finished，并返回完整事件流。
async def _wait_for_finished(events_path: Path, *, timeout_s: float = 10.0) -> list[dict[str, object]]:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if events_path.is_file():
            try:
                events = [
                    json.loads(line)
                    for line in events_path.read_text(encoding="utf-8").splitlines()
                    if line
                ]
            except (OSError, json.JSONDecodeError):
                events = []
            if any(event.get("type") == "run.finished" for event in events):
                return [event for event in events if isinstance(event, dict)]
        await asyncio.sleep(0.05)
    raise AssertionError(f"run.finished not written: {events_path}")


# 等待 daemon 因测试故障点硬退出，确认故障发生在目标持久化边界之后。
async def _wait_for_exit(proc: subprocess.Popen[bytes], *, timeout_s: float = 10.0) -> None:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            return
        await asyncio.sleep(0.05)
    raise AssertionError("daemon did not exit after injected crash")


# 功能：四个崩溃窗口均由真实 daemon A→B 进程恢复，且原 run/tool_use 只完成一次
# 设计：WAITING 先验证重连 pending；其余阶段由 A 在持久化边界退出、B 按四态规则接管，
#       最终以 marker、events.jsonl 和 permission ack 同时锁定不重放/不重复 finished。
@pytest.mark.parametrize(
    ("crash_point", "expected_status", "expected_reason", "marker_expected"),
    [
        ("after_waiting_permission_saved", "success", None, True),
        ("after_permission_approved_saved", "success", None, True),
        ("after_execution_started_saved", "failed", "execution_outcome_unknown", False),
        ("after_tool_result_saved", "success", None, True),
    ],
)
async def test_real_daemon_recovery_matrix(
    free_port: int,
    daemon_sessions_dir: Path,
    tmp_path: Path,
    crash_point: str,
    expected_status: str,
    expected_reason: str | None,
    marker_expected: bool,
) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    proc_a = await _start_daemon(free_port, daemon_sessions_dir, crash_point=crash_point)
    proc_b: subprocess.Popen[bytes] | None = None
    writer_a: asyncio.StreamWriter | None = None
    writer_b: asyncio.StreamWriter | None = None
    try:
        reader_a, writer_a = await asyncio.open_connection("127.0.0.1", free_port)
        created = await _send_recv(
            reader_a,
            writer_a,
            "session.create",
            {"mode": "chat", "workspace_path": str(workspace)},
            req_id="create",
        )
        session_id = str(created["result"]["session_id"])
        sent = await _send_recv(
            reader_a,
            writer_a,
            "session.send_message",
            {"session_id": session_id, "content": "run recovery e2e"},
            req_id="send",
        )
        run_id = str(sent["result"]["run_id"])
        checkpoint = daemon_sessions_dir / session_id / "runs" / run_id / "run_state.json"
        initial = await _wait_for_phase(checkpoint, "waiting_permission")
        pending_tool = initial["pending_tool"]
        assert isinstance(pending_tool, dict)
        tool_use_id = str(pending_tool["tool_use_id"])
        assert run_id == str(initial["run_id"])

        if crash_point == "after_waiting_permission_saved":
            await _wait_for_exit(proc_a)
        else:
            try:
                approval = await _send_recv(
                    reader_a,
                    writer_a,
                    "permission.respond",
                    {"tool_use_id": tool_use_id, "decision": "allow_once"},
                    req_id="approve",
                )
                if crash_point != "after_permission_approved_saved":
                    assert approval["result"]["status"] == "accepted"
            except (ConnectionResetError, BrokenPipeError, asyncio.IncompleteReadError, json.JSONDecodeError):
                assert crash_point == "after_permission_approved_saved"
            await _wait_for_exit(proc_a)

        if writer_a is not None:
            await _close_writer(writer_a)
            writer_a = None

        proc_b = await _start_daemon(free_port, daemon_sessions_dir)
        reader_b, writer_b = await asyncio.open_connection("127.0.0.1", free_port)

        if crash_point == "after_waiting_permission_saved":
            pending = await _send_recv(
                reader_b,
                writer_b,
                "permission.pending",
                {"session_id": session_id},
                req_id="pending",
            )
            pending_items = pending["result"]["pending"]
            assert len(pending_items) == 1
            assert pending_items[0]["tool_use_id"] == tool_use_id
            approval = await _send_recv(
                reader_b,
                writer_b,
                "permission.respond",
                {"tool_use_id": tool_use_id, "decision": "allow_once"},
                req_id="approve-after-reconnect",
            )
            assert approval["result"]["status"] == "accepted"

        events_path = daemon_sessions_dir / session_id / "runs" / run_id / "events.jsonl"
        events = await _wait_for_finished(events_path)
        finished = [event for event in events if event.get("type") == "run.finished"]
        assert len(finished) == 1
        assert finished[0]["run_id"] == run_id
        assert finished[0]["status"] == expected_status
        assert finished[0].get("reason") == expected_reason
        assert (workspace / "recovery-marker.txt").is_file() is marker_expected
        if marker_expected:
            assert (workspace / "recovery-marker.txt").read_text(encoding="utf-8") == "executed"

        duplicate = await _send_recv(
            reader_b,
            writer_b,
            "permission.respond",
            {"tool_use_id": tool_use_id, "decision": "allow_once"},
            req_id="duplicate",
        )
        assert duplicate["result"]["status"] == "duplicate"
        unknown = await _send_recv(
            reader_b,
            writer_b,
            "permission.respond",
            {"tool_use_id": "unknown-tool-use", "decision": "allow_once"},
            req_id="unknown",
        )
        assert unknown["result"]["status"] == "unknown"
    finally:
        if writer_a is not None:
            await _close_writer(writer_a)
        if writer_b is not None:
            await _close_writer(writer_b)
        await _stop_daemon(proc_a)
        if proc_b is not None:
            await _stop_daemon(proc_b)
