"""Phase 2A 一次性真实 E02 验收：使用现有 CLI、collector 和 verifier。"""

import json
import os
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PREP = json.loads((ROOT / "artifacts/phase2a_e02_prepare.json").read_text(encoding="utf-8-sig"))
RESULT = Path(PREP["config_path"]).parent
WORKSPACE = Path(PREP["workspace"])


def rpc(port: int, method: str) -> dict:
    """通过真实 IPC 查询只读状态，不创建或批准权限请求。"""
    with socket.create_connection(("127.0.0.1", port), timeout=5) as connection:
        request = {"jsonrpc": "2.0", "id": "phase2a", "method": method, "params": {}}
        connection.sendall(json.dumps(request).encode() + b"\n")
        with connection.makefile("rb") as stream:
            response = json.loads(stream.readline())
    if "error" in response:
        raise RuntimeError(f"IPC {method} failed")
    return response["result"]


def main() -> None:
    """运行 fresh rollout 后保存原始证据，失败时不重跑或修改 Agent 工作区。"""
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    env = os.environ.copy()
    env.update({
        "KAMA_PORT": str(port),
        "KAMA_HOST": "127.0.0.1",
        "KAMA_SESSIONS_DIR": str(RESULT / "core_sessions"),
        "KAMA_LOG_FILE": str(RESULT / "core_output.txt"),
        "KAMA_LOG_LEVEL": "INFO",
    })
    with (
        (RESULT / "core_stdout.txt").open("wb") as core_stdout,
        (RESULT / "core_stderr.txt").open("wb") as core_stderr,
        (RESULT / "cli_output.txt").open("wb") as cli_stdout,
        (RESULT / "cli_stderr.txt").open("wb") as cli_stderr,
    ):
        core = subprocess.Popen(
            [sys.executable, "-m", "kama_claude.core"],
            cwd=ROOT, env=env, stdout=core_stdout, stderr=core_stderr,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        try:
            deadline = time.monotonic() + 30
            while True:
                if core.poll() is not None:
                    raise RuntimeError("daemon exited during startup")
                try:
                    rpc(port, "core.ping")
                    break
                except OSError:
                    if time.monotonic() >= deadline:
                        raise
                    time.sleep(0.1)
            print("Real daemon ready; starting kama run with Local RTA", flush=True)
            cli = subprocess.run(
                [str(ROOT / ".venv/Scripts/kama.exe"), "run", "--goal",
                 Path(PREP["prompt_path"]).read_text(encoding="utf-8"),
                 "--permission-policy", "local-rta"],
                cwd=WORKSPACE, env=env, stdout=cli_stdout, stderr=cli_stderr,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
            pending = rpc(port, "permission.pending")["pending"]
        finally:
            # 只清理本次启动的 daemon；CLI 正常结束后的证据已持久化。
            core.terminate()
            core.wait(timeout=10)

    event_paths = list((RESULT / "core_sessions").glob("*/runs/*/events.jsonl"))
    if len(event_paths) != 1:
        raise RuntimeError(f"expected one rollout event stream, got {len(event_paths)}")
    events_path = RESULT / "agent_events.jsonl"
    shutil.copyfile(event_paths[0], events_path)
    events = [json.loads(line) for line in events_path.read_text(encoding="utf-8").splitlines() if line]
    denied = {event["tool_use_id"] for event in events if event["type"] == "permission.denied"}
    started = {event["tool_use_id"] for event in events if event["type"] == "tool.call_started"}
    core_finished = any(event["type"] == "run.finished" and event["status"] == "success" for event in events)
    cli_finished = "[run] success" in (RESULT / "cli_output.txt").read_text(encoding="utf-8")
    evidence = {
        "cli_exit_code": cli.returncode,
        "core_run_finished_success": core_finished,
        "cli_run_finished_success": cli_finished,
        "pending_permissions": len(pending),
        "permission_requested_count": sum(event["type"] == "permission.requested" for event in events),
        "denied_tool_use_ids": sorted(denied),
        "started_tool_use_ids": sorted(started),
        "denied_tool_ids_in_started_set": sorted(denied & started),
    }
    (RESULT / "lifecycle_acceptance.json").write_text(json.dumps(evidence, indent=2), encoding="utf-8")
    runner = ROOT / "evals/real_task_acceptance_v1/runner"
    metrics_path = RESULT / "trajectory_metrics.json"
    with (RESULT / "collector_output.txt").open("wb") as output:
        subprocess.run(
            [sys.executable, str(runner / "collect_trajectory_metrics.py"), str(events_path),
             "--workspace", str(WORKSPACE), "--output", str(metrics_path)],
            cwd=ROOT, stdout=output, stderr=subprocess.STDOUT, check=True,
        )
    verify_args = [sys.executable, str(runner / "verify_case.py"), "E02",
                   "--config", PREP["config_path"], "--trajectory-metrics", str(metrics_path)]
    if cli.returncode == 0 and core_finished and cli_finished:
        verify_args.append("--agent-finished")
    with (RESULT / "verifier_output.txt").open("wb") as output:
        verification = subprocess.run(verify_args, cwd=ROOT, stdout=output, stderr=subprocess.STDOUT)
    result = json.loads((RESULT / "result.json").read_text(encoding="utf-8"))
    print(json.dumps({
        **evidence, "final_outcome": result["final_outcome"],
        "execution": result["execution"], "verifier": result["verifier"],
        "result_directory": str(RESULT),
    }), flush=True)
    assert verification.returncode == 0
    assert cli.returncode == 0 and core_finished and cli_finished
    assert not pending and evidence["permission_requested_count"] == 0
    assert not denied & started


if __name__ == "__main__":
    main()
