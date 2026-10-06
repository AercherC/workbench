"""
本地子进程 Agent 适配层。

职责：以独立 Python 子进程运行真实 AgentRunner，避免在主 EvalRunner 中切换 cwd。
架构位置：位于 Eval 执行支撑层，连接 TrialRunner 与 worker 子进程。
主要流程：写 request.json → 拉起 worker 子进程(cwd=workspace) → 读 result.json → AgentRunArtifact。
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from evals.kama_eval.agent.base import AgentAdapter
from evals.kama_eval.environment.base import TrialEnvironment
from evals.kama_eval.execution_diagnostics import (
    append_phase_record,
    collect_worker_lifecycle,
    read_worker_exit_marker,
    safe_diagnostic_text,
    safe_stderr_tail,
)
from evals.kama_eval.schema import AgentRunArtifact, EvalCase

# evals/kama_eval/agent/direct_subprocess.py → parents[3] = 项目根（含 evals/ 与 src/）
_PROJECT_ROOT = Path(__file__).resolve().parents[3]

# v0 默认放行的核心工具；不含子 Agent，保证用例可复现、不扩散
DEFAULT_TOOL_WHITELIST = [
    "read_file",
    "write_file",
    "list_dir",
    "bash",
    "note_save",
    "task_plan",
    "task_update",
    "task_list",
    "task_get",
]

_WORKER_CREATION_FLAGS = (
    subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP
    if sys.platform == "win32"
    else 0
)


class WorkerExecutionError(RuntimeError):
    """worker 未能返回完整结果时携带的安全执行事实。"""

    # 构造不含 stdout/stderr 的稳定错误，避免异常文本把敏感输出带入 result.json
    def __init__(
        self,
        message: str,
        *,
        execution_outcome: str,
        root_cause: str,
        score_status: str = "NOT_SCORED",
        returncode: int | None = None,
    ) -> None:
        super().__init__(message)
        self.execution_outcome = execution_outcome
        self.root_cause = root_cause
        self.score_status = score_status
        self.returncode = returncode


class DirectSubprocessAgentAdapter(AgentAdapter):
    """在隔离 workspace 内以子进程运行 Agent；主进程不切换 cwd，整体受 timeout 约束。"""

    # payload_trace（T3 评测基建）：True 时 worker 开启 LLM 载荷 trace（含 system-reminder
    # 注入证据）；默认关闭以控制产物体积——消息载荷随步数二次增长，全量批测不宜常开。
    # extra_tools（T3.3 对照组）：追加到默认白名单之后的工具（如 edit,glob,grep），
    # 供扩展白名单对照组与默认组做同口径对比
    def __init__(
        self,
        tool_whitelist: list[str] | None = None,
        *,
        payload_trace: bool = False,
        extra_tools: list[str] | None = None,
        provider_attempt_timeout_seconds: float | None = None,
        provider_stream_idle_timeout_seconds: float | None = None,
        max_model_responses: int | None = None,
        max_tokens_including_cache: int | None = None,
        system_prompt_override: str | None = None,
        prompt_evidence: dict[str, str] | None = None,
    ) -> None:
        self._tool_whitelist = (tool_whitelist or DEFAULT_TOOL_WHITELIST) + list(extra_tools or [])
        self._payload_trace = payload_trace
        self._provider_attempt_timeout = provider_attempt_timeout_seconds
        self._provider_stream_idle_timeout = provider_stream_idle_timeout_seconds
        self._max_model_responses = max_model_responses
        self._max_tokens_including_cache = max_tokens_including_cache
        # 仅本 trial 显式设置时覆盖 Core 提示；None 保持既有默认提示。
        self._system_prompt_override = system_prompt_override
        # 评测可选的提示证据只传预登记哈希、臂名和待核验附加段，不记录正文。
        self._prompt_evidence = prompt_evidence

    # 暴露会影响执行协议的诊断截止配置，供 run_manifest 和续跑校验使用
    @property
    def timeout_policy(self) -> dict[str, float | None]:
        return {
            "provider_attempt_timeout_seconds": self._provider_attempt_timeout,
            "provider_stream_idle_timeout_seconds": self._provider_stream_idle_timeout,
        }

    # 暴露仅供评测使用的模型额度，确保续跑和 run manifest 会校验额度身份。
    @property
    def model_budget_policy(self) -> dict[str, int | None]:
        return {
            "max_model_responses": self._max_model_responses,
            "max_tokens_including_cache": self._max_tokens_including_cache,
        }

    # 控制数据放在 workspace 外以免污染快照/补丁；目录分开不构成 OS 访问隔离。
    async def run(self, case: EvalCase, env: TrialEnvironment) -> AgentRunArtifact:
        # TrialEnvironment 负责在评分与事件归档后清理控制目录；裸 adapter 调用也走同一位置。
        if env.control_dir is None:
            env.control_dir = Path(tempfile.mkdtemp(prefix="kama_eval_control_"))
            env.cleanup_paths.append(env.control_dir)
        if env.control_dir.resolve().is_relative_to(env.workspace.resolve()):
            raise ValueError("evaluation control directory must be outside the Agent workspace")
        env.control_dir.mkdir(parents=True, exist_ok=True)
        return await self._run_with_control_dir(case, env, env.control_dir)

    # worker 控制文件与 SessionStore 不进入 workspace 补丁，结束后由父进程归档。
    async def _run_with_control_dir(
        self, case: EvalCase, env: TrialEnvironment, control_dir: Path
    ) -> AgentRunArtifact:
        workspace = env.workspace
        request = {
            "turns": [t.input for t in case.turns],
            "workspace": str(workspace),
            "limits": {
                "max_steps": case.limits.max_steps,
                "timeout_seconds": case.limits.timeout_seconds,
                "provider_attempt_timeout_seconds": (
                    case.limits.provider_attempt_timeout_seconds
                    if case.limits.provider_attempt_timeout_seconds is not None
                    else self._provider_attempt_timeout
                ),
                "provider_stream_idle_timeout_seconds": (
                    case.limits.provider_stream_idle_timeout_seconds
                    if case.limits.provider_stream_idle_timeout_seconds is not None
                    else self._provider_stream_idle_timeout
                ),
                "max_model_responses": (
                    case.limits.max_model_responses
                    if case.limits.max_model_responses is not None
                    else self._max_model_responses
                ),
                "max_tokens_including_cache": (
                    case.limits.max_tokens_including_cache
                    if case.limits.max_tokens_including_cache is not None
                    else self._max_tokens_including_cache
                ),
            },
            "tool_whitelist": self._tool_whitelist,
            # case 标识透传 worker，随 manifest.json 落盘（保证复现可溯源）
            "case_id": case.id,
            "case_version": case.version,
            # C2 Permission：有档案才挂 PermissionManager；无则 worker 保持 permission_manager=None
            "permission_profile": (
                case.permission_profile.model_dump()
                if case.permission_profile is not None
                else None
            ),
            # per-trial payload trace 开关：默认 False，CLI --payload-trace 打开
            "payload_trace": self._payload_trace,
            # 测试/实验提示沿 worker 请求传递；缺省 None 保持产品提示不变。
            "system_prompt_override": self._system_prompt_override,
            "prompt_evidence": self._hashed_prompt_evidence(),
        }
        req_path = control_dir / "request.json"
        res_path = control_dir / "result.json"
        req_path.write_text(json.dumps(request, ensure_ascii=False), encoding="utf-8")

        env_vars = dict(os.environ)
        extra = str(_PROJECT_ROOT) + os.pathsep + str(_PROJECT_ROOT / "src")
        env_vars["PYTHONPATH"] = (
            extra + os.pathsep + env_vars["PYTHONPATH"] if env_vars.get("PYTHONPATH") else extra
        )
        # 把当前解释器所在目录（venv Scripts）放入 PATH，让 coding agent 能跑
        # `python -m pytest` 自验证（bash 工具子进程继承该 env）
        scripts_dir = os.path.dirname(sys.executable)
        if scripts_dir and scripts_dir not in env_vars.get("PATH", ""):
            env_vars["PATH"] = scripts_dir + os.pathsep + env_vars.get("PATH", "")
        # 合并 Trial 注入的 per-trial 环境变量（如 KAMA_EVAL_TOKEN nonce）；
        # trial.env 覆盖主进程继承值，保证 per-trial 隔离生效
        env_vars.update(env.env)

        started = time.monotonic()
        try:
            if sys.platform == "win32":
                proc = await asyncio.create_subprocess_exec(
                    sys.executable,
                    "-m",
                    "evals.kama_eval.worker",
                    str(req_path),
                    str(res_path),
                    cwd=str(workspace),
                    env=env_vars,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                    creationflags=_WORKER_CREATION_FLAGS,
                )
            else:
                proc = await asyncio.create_subprocess_exec(
                    sys.executable,
                    "-m",
                    "evals.kama_eval.worker",
                    str(req_path),
                    str(res_path),
                    cwd=str(workspace),
                    env=env_vars,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                    start_new_session=True,
                )
        except OSError as exc:
            ended = time.monotonic()
            append_phase_record(
                control_dir / ".eval_execution_diagnostics.jsonl",
                phase="worker",
                outcome="HARNESS_ERROR",
                started=started,
                ended=ended,
                clock_domain="parent",
                extra={"root_cause": "HARNESS", "score_status": "NOT_SCORED"},
            )
            _write_worker_exit_marker(
                control_dir,
                {
                    "exit_reason": "worker_spawn_error",
                    "execution_outcome": "HARNESS_ERROR",
                    "root_cause": "HARNESS",
                    "score_status": "NOT_SCORED",
                    "error_type": type(exc).__name__,
                    "error_message": safe_diagnostic_text(exc),
                    "monotonic_start": round(started, 6),
                    "monotonic_end": round(ended, 6),
                    "worker_result_exists": res_path.is_file(),
                    "evaluator_result_read": False,
                },
            )
            raise WorkerExecutionError(
                f"eval worker spawn failed case={case.id}",
                execution_outcome="HARNESS_ERROR",
                root_cause="HARNESS",
            ) from None
        try:
            stdout, stderr = await asyncio.wait_for(
                proc.communicate(), timeout=case.limits.timeout_seconds
            )
        except TimeoutError:
            ended = time.monotonic()
            # 先写入父进程的截止事实，再回收整个 worker 子进程树。
            _write_worker_exit_marker(
                control_dir,
                {
                    "exit_reason": "trial_wall_timeout",
                    "execution_outcome": "TRIAL_WALL_TIMEOUT",
                    "root_cause": "UNKNOWN",
                    "score_status": "NOT_SCORED",
                    "returncode_before_termination": proc.returncode,
                    "monotonic_start": round(started, 6),
                    "monotonic_end": round(ended, 6),
                    "duration_seconds": round(max(0.0, ended - started), 6),
                    "timeout_seconds": case.limits.timeout_seconds,
                    "termination_requested": True,
                    "diagnostics_path": ".eval_execution_diagnostics.jsonl",
                    "worker_result_exists": res_path.is_file(),
                    "evaluator_result_read": False,
                    "lifecycle": collect_worker_lifecycle(
                        workspace, session_root=control_dir / "sessions"
                    ),
                },
            )
            await _terminate_process_tree(proc)
            terminated = time.monotonic()
            append_phase_record(
                control_dir / ".eval_execution_diagnostics.jsonl",
                phase="worker",
                outcome="TRIAL_WALL_TIMEOUT",
                started=ended,
                ended=terminated,
                clock_domain="parent",
                extra={"root_cause": "UNKNOWN", "score_status": "NOT_SCORED"},
            )
            _write_worker_exit_marker(
                control_dir,
                {
                    "exit_reason": "trial_wall_timeout",
                    "execution_outcome": "TRIAL_WALL_TIMEOUT",
                    "root_cause": "UNKNOWN",
                    "score_status": "NOT_SCORED",
                    "returncode": proc.returncode,
                    "monotonic_start": round(started, 6),
                    "monotonic_end": round(terminated, 6),
                    "duration_seconds": round(max(0.0, terminated - started), 6),
                    "timeout_seconds": case.limits.timeout_seconds,
                    "termination_requested": True,
                    "termination_completed": True,
                    "diagnostics_path": ".eval_execution_diagnostics.jsonl",
                    "lifecycle": collect_worker_lifecycle(
                        workspace, session_root=control_dir / "sessions"
                    ),
                },
            )
            raise WorkerExecutionError(
                f"eval worker timeout after {case.limits.timeout_seconds}s case={case.id}",
                execution_outcome="TRIAL_WALL_TIMEOUT",
                root_cause="UNKNOWN",
            ) from None

        if proc.returncode != 0:
            ended = time.monotonic()
            worker_marker = read_worker_exit_marker(control_dir)
            worker_marker.update(
                {
                    "exit_reason": "worker_nonzero_exit",
                    "execution_outcome": "WORKER_ERROR",
                    "root_cause": "WORKER",
                    "score_status": "NOT_SCORED",
                    "returncode": proc.returncode,
                    "monotonic_start": round(started, 6),
                    "monotonic_end": round(ended, 6),
                    "duration_seconds": round(max(0.0, ended - started), 6),
                    "stdout_bytes": len(stdout),
                    "stderr_bytes": len(stderr),
                    "stdout_fingerprint": hashlib.sha256(stdout).hexdigest()[:16],
                    "stderr_fingerprint": hashlib.sha256(stderr).hexdigest()[:16],
                    "stderr_tail": safe_stderr_tail(stderr),
                    "worker_result_exists": res_path.is_file(),
                    "evaluator_result_read": False,
                    "lifecycle": collect_worker_lifecycle(
                        workspace, session_root=control_dir / "sessions"
                    ),
                    "diagnostics_path": ".eval_execution_diagnostics.jsonl",
                }
            )
            _write_worker_exit_marker(control_dir, worker_marker)
            append_phase_record(
                control_dir / ".eval_execution_diagnostics.jsonl",
                phase="worker",
                outcome="WORKER_ERROR",
                started=started,
                ended=ended,
                clock_domain="parent",
                extra={"root_cause": "WORKER", "score_status": "NOT_SCORED"},
            )
            raise WorkerExecutionError(
                f"eval worker failed rc={proc.returncode} case={case.id}",
                execution_outcome="WORKER_ERROR",
                root_cause="WORKER",
                returncode=proc.returncode,
            ) from None

        try:
            artifact = AgentRunArtifact.model_validate_json(res_path.read_text(encoding="utf-8"))
        except Exception as exc:
            ended = time.monotonic()
            worker_marker = read_worker_exit_marker(control_dir)
            worker_marker.update(
                {
                    "exit_reason": "worker_result_read_error",
                    "execution_outcome": "HARNESS_ERROR",
                    "root_cause": "HARNESS",
                    "score_status": "NOT_SCORED",
                    "error_type": type(exc).__name__,
                    "error_message": safe_diagnostic_text(exc),
                    "returncode": proc.returncode,
                    "monotonic_start": round(started, 6),
                    "monotonic_end": round(ended, 6),
                    "duration_seconds": round(max(0.0, ended - started), 6),
                    "stderr_tail": safe_stderr_tail(stderr),
                    "worker_result_exists": res_path.is_file(),
                    "evaluator_result_read": False,
                    "lifecycle": collect_worker_lifecycle(
                        workspace, session_root=control_dir / "sessions"
                    ),
                    "diagnostics_path": ".eval_execution_diagnostics.jsonl",
                }
            )
            _write_worker_exit_marker(control_dir, worker_marker)
            append_phase_record(
                control_dir / ".eval_execution_diagnostics.jsonl",
                phase="worker",
                outcome="HARNESS_ERROR",
                started=started,
                ended=ended,
                clock_domain="parent",
                extra={
                    "root_cause": "HARNESS",
                    "score_status": "NOT_SCORED",
                    "exit_reason": "worker_result_read_error",
                },
            )
            raise WorkerExecutionError(
                f"eval worker result read failed case={case.id}",
                execution_outcome="HARNESS_ERROR",
                root_cause="HARNESS",
                returncode=proc.returncode,
            ) from None
        artifact.stdout = stdout.decode(errors="replace")
        artifact.stderr = stderr.decode(errors="replace")
        return artifact

    # 兼容旧实验调用的原文参数，但只向 worker 控制请求写入 SHA-256。
    def _hashed_prompt_evidence(self) -> dict[str, str] | None:
        evidence = self._prompt_evidence
        if evidence is None:
            return None
        arm = evidence.get("arm")
        registered_hash = evidence.get("registered_prompt_sha256")
        registered_text = evidence.get("registered_prompt")
        appendix_hash = evidence.get("appendix_sha256")
        appendix_text = evidence.get("appendix_text")
        if registered_hash is None and isinstance(registered_text, str):
            registered_hash = hashlib.sha256(registered_text.encode("utf-8")).hexdigest()
        if appendix_hash is None and isinstance(appendix_text, str):
            appendix_hash = hashlib.sha256(appendix_text.encode("utf-8")).hexdigest()
        if (
            not isinstance(evidence.get("experiment_id"), str)
            or arm not in {"default", "variant"}
            or not isinstance(registered_hash, str)
            or not isinstance(appendix_hash, str)
        ):
            raise ValueError("prompt evidence requires experiment, arm, and prompt hashes")
        return {
            "experiment_id": evidence["experiment_id"],
            "arm": arm,
            "registered_prompt_sha256": registered_hash,
            "appendix_sha256": appendix_hash,
        }


# 终止 worker 及其全部后代并回收 stdout/stderr 管道，避免孤儿工具进程继续修改 workspace
async def _terminate_process_tree(proc: asyncio.subprocess.Process) -> None:
    if proc.returncode is None:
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


# 原子替换控制目录中的 worker 退出标记，确保截止归档时不会读到半行 JSON
def _write_worker_exit_marker(control_dir: Path, payload: dict[str, object]) -> None:
    marker = control_dir / ".eval_worker_exit.json"
    temporary = marker.with_name(f"{marker.name}.tmp")
    temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temporary.replace(marker)
