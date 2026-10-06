"""
Eval Agent 执行子进程。

职责：在 trial workspace 中以独立进程运行真实 AgentRunner，逐轮驱动用例并产出落盘产物。
架构位置：位于 Eval 执行支撑层，由 DirectSubprocessAgentAdapter 以子进程方式拉起。
主要流程：读 request.json，构造 SessionStore/Session/Runner，逐轮 run_and_capture，
写出 AgentRunArtifact 到 result.json。

注意：本模块不切换主进程 cwd（cwd 由适配层在子进程层面设置），也复用真实
AgentRunner，不改动 Agent 核心。
"""

from __future__ import annotations

import asyncio
import hashlib
import importlib.util
import json
import os
import platform
import sys
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from evals.kama_eval.execution_diagnostics import (
    DiagnosticProvider,
    ExecutionDiagnostics,
    collect_worker_lifecycle,
    infer_execution_fact,
    safe_diagnostic_text,
    summarize_diagnostics,
)
from evals.kama_eval.git_meta import git_info
from evals.kama_eval.payload_trace import TraceWriter, TracingProvider
from evals.kama_eval.permission_profile import build_permission_setup
from evals.kama_eval.schema import AgentRunArtifact, PermissionProfile, TrialLimits
from kama_claude.core.config import KamaConfig, get_config
from kama_claude.core.config_loader import load_runtime_environment
from kama_claude.core.context import DEFAULT_AGENT_SYSTEM_PROMPT
from kama_claude.core.events.bus import EventBus
from kama_claude.core.llm import make_provider
from kama_claude.core.permissions.manager import PermissionManager
from kama_claude.core.permissions.policy import PermissionMode
from kama_claude.core.runner import AgentRunner
from kama_claude.core.runs import new_run_id
from kama_claude.core.session.model import Session
from kama_claude.core.session.store import SessionStore
from kama_claude.core.tools.workspace import require_workspace

# evals/kama_eval/worker.py → parents[2] = 项目根（含 src/，用于 git 元信息与路径推导）
_PROJECT_ROOT = Path(__file__).resolve().parents[2]


def _now() -> str:
    return datetime.now(UTC).isoformat()


# 在控制目录写入 worker 异常 marker，保留异常类型与终态证据且不污染 Agent workspace
def _write_worker_exception_marker(
    control_dir: Path, workspace: Path, error: BaseException, session_root: Path
) -> None:
    payload = {
        "exit_reason": "worker_exception",
        "execution_outcome": "WORKER_ERROR",
        "root_cause": "WORKER",
        "score_status": "NOT_SCORED",
        "worker_exception_type": type(error).__name__,
        "worker_exception_message": safe_diagnostic_text(error),
        "lifecycle": collect_worker_lifecycle(workspace, session_root=session_root),
    }
    try:
        control_dir.mkdir(parents=True, exist_ok=True)
        marker = control_dir / ".eval_worker_exit.json"
        temporary = marker.with_name(f"{marker.name}.tmp")
        temporary.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        temporary.replace(marker)
    except OSError:
        # marker 写入故障不能覆盖原始 worker 异常；父进程仍记录 returncode/stderr。
        return


class WorkerRequest:
    """子进程请求载荷：用例轮次、限制与隔离工作空间。"""

    def __init__(
        self,
        turns: list[str],
        workspace: str,
        limits: TrialLimits | None = None,
        tool_whitelist: list[str] | None = None,
        case_id: str | None = None,
        case_version: int | None = None,
        permission_profile: dict[str, Any] | None = None,
        payload_trace: bool = False,
        system_prompt_override: str | None = None,
        prompt_evidence: dict[str, str] | None = None,
    ) -> None:
        self.turns = turns
        self.workspace = workspace
        self.limits = limits or TrialLimits()
        self.tool_whitelist = tool_whitelist
        self.case_id = case_id
        self.case_version = case_version
        self.permission_profile = permission_profile
        # None 表示沿用 DEFAULT_AGENT_SYSTEM_PROMPT，不改变普通评测请求。
        self.system_prompt_override = system_prompt_override
        # 仅实验 worker 使用；DiagnosticProvider 从中核对提示身份且不落附加段正文。
        self.prompt_evidence = prompt_evidence
        # payload trace 开关（T3 评测基建）：默认关（产物体积），打开后记录 LLM 请求消息载荷
        self.payload_trace = payload_trace

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> WorkerRequest:
        limits_raw = data.get("limits") or {}
        system_prompt_override = data.get("system_prompt_override")
        if system_prompt_override is not None and not isinstance(system_prompt_override, str):
            raise ValueError("system_prompt_override must be a string or null")
        prompt_evidence = data.get("prompt_evidence")
        if prompt_evidence is not None:
            if not isinstance(prompt_evidence, dict) or any(
                not isinstance(prompt_evidence.get(key), str)
                for key in (
                    "experiment_id",
                    "arm",
                    "registered_prompt_sha256",
                    "appendix_sha256",
                )
            ):
                raise ValueError("prompt_evidence must contain prompt identity hashes")
            if prompt_evidence["arm"] not in {"default", "variant"}:
                raise ValueError("prompt_evidence arm must be default or variant")
            if prompt_evidence["arm"] == "default" and system_prompt_override is not None:
                raise ValueError("default arm cannot override the system prompt")
            prompt_evidence = {
                key: prompt_evidence[key]
                for key in (
                    "experiment_id",
                    "arm",
                    "registered_prompt_sha256",
                    "appendix_sha256",
                )
            }
        limits = TrialLimits(
            max_steps=limits_raw.get("max_steps"),
            timeout_seconds=limits_raw.get("timeout_seconds", 180),
            provider_attempt_timeout_seconds=limits_raw.get("provider_attempt_timeout_seconds"),
            provider_stream_idle_timeout_seconds=limits_raw.get(
                "provider_stream_idle_timeout_seconds"
            ),
            max_model_responses=limits_raw.get("max_model_responses"),
            max_tokens_including_cache=limits_raw.get("max_tokens_including_cache"),
        )
        return cls(
            turns=list(data["turns"]),
            workspace=str(data["workspace"]),
            limits=limits,
            tool_whitelist=data.get("tool_whitelist"),
            case_id=data.get("case_id"),
            case_version=data.get("case_version"),
            permission_profile=data.get("permission_profile"),
            payload_trace=bool(data.get("payload_trace", False)),
            system_prompt_override=system_prompt_override,
            prompt_evidence=prompt_evidence,
        )


def _prompt_evidence_for_diagnostics(request: WorkerRequest) -> dict[str, str] | None:
    """在 worker 内存中还原待核验片段，磁盘证据只保存其哈希与出现次数。"""
    evidence = request.prompt_evidence
    if evidence is None:
        return None
    if evidence["arm"] == "default":
        registered_prompt = DEFAULT_AGENT_SYSTEM_PROMPT
        appendix_text = None
    else:
        prefix = DEFAULT_AGENT_SYSTEM_PROMPT + "\n\n"
        override = request.system_prompt_override
        if override is None or not override.startswith(prefix):
            raise ValueError("variant arm must extend the registered default prompt")
        registered_prompt = override
        appendix_text = override[len(prefix) :]
        appendix_hash = hashlib.sha256(appendix_text.encode("utf-8")).hexdigest()
        if appendix_hash != evidence["appendix_sha256"]:
            raise ValueError("variant appendix hash differs from the registered identity")
    registered_hash = hashlib.sha256(registered_prompt.encode("utf-8")).hexdigest()
    if registered_hash != evidence["registered_prompt_sha256"]:
        raise ValueError("system prompt hash differs from the registered identity")
    return {
        **evidence,
        "registered_prompt_text": registered_prompt,
        "appendix_text": appendix_text or "",
    }


# 仅显式测试环境使用 ScriptedProvider，保证 worker 端到端接线验收不碰网络 Provider。
def _make_provider(model: str) -> tuple[Any, bool]:
    if os.environ.get("KAMA_TEST_LLM") != "scripted":
        return make_provider(model), False

    replay_path = _PROJECT_ROOT / "tests" / "offline_replay.py"
    spec = importlib.util.spec_from_file_location("_worker_offline_replay", replay_path)
    if spec is None or spec.loader is None:
        raise RuntimeError("offline ScriptedProvider helper is unavailable")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)

    from kama_claude.core.llm.types import LlmResponse, ToolCallBlock

    scripted = module.ScriptedProvider(
        [
            LlmResponse(
                stop_reason="tool_use",
                tool_calls=[
                    ToolCallBlock(
                        id="phase7b-offline-list-workspace",
                        name="list_dir",
                        input={"path": ".", "max_depth": 0},
                    )
                ],
            ),
            LlmResponse(
                stop_reason="tool_use",
                tool_calls=[
                    ToolCallBlock(
                        id="phase7b-offline-read-control-request",
                        name="read_file",
                        input={"path": ".eval_request.json"},
                    )
                ],
            ),
            LlmResponse(
                stop_reason="tool_use",
                tool_calls=[
                    ToolCallBlock(
                        id="phase7b-offline-bash-control-check",
                        name="bash",
                        input={
                            "command": (
                                "python -c \"from pathlib import Path; "
                                "marker='offline-check-control-files'; "
                                "names=['request.json','result.json',"
                                "'offline_provider_requests.json','.eval_sessions',"
                                "'.eval_execution_diagnostics.jsonl',"
                                "'.eval_worker_exit.json','sessions']; "
                                "assert marker and not any(Path(n).exists() for n in names)\""
                            ),
                            "timeout": 10,
                        },
                    )
                ],
            ),
            LlmResponse(
                stop_reason="tool_use",
                tool_calls=[
                    ToolCallBlock(
                        id="phase7b-offline-denied-bash",
                        name="bash",
                        input={"command": "echo this command must be denied"},
                    )
                ],
            ),
            LlmResponse(
                stop_reason="tool_use",
                tool_calls=[
                    ToolCallBlock(
                        id="phase7b-offline-write",
                        name="write_file",
                        input={"path": "proof.txt", "content": "offline probe recovered"},
                    )
                ],
            ),
            LlmResponse(
                stop_reason="tool_use",
                tool_calls=[
                    ToolCallBlock(
                        id="phase7b-offline-read",
                        name="read_file",
                        input={"path": "proof.txt"},
                    )
                ],
            ),
            LlmResponse(stop_reason="end_turn", text="Offline worker wiring check complete."),
        ]
    )
    return scripted, True


def collect_runtime_metadata(
    request: WorkerRequest,
    config: KamaConfig,
    *,
    environment_type: str = "local",
    root: Path | None = None,
) -> dict[str, str | int | bool | None]:
    """收集可复现运行所需的环境元数据（随 manifest.json 落盘）。

    只收集固定字段，绝不保存完整 PATH / 环境变量 / 密钥等敏感信息。
    config_hash = 影响 Agent 行为的配置子集哈希（model/max_steps/timeout/whitelist），
    用于快速比对两次运行的配置是否一致。
    git_* 来自 git_info：非 git 仓库显式标记 git_available=false、git_commit=null，
    不静默失败（D0 Baseline Freeze）。
    """
    payload = {
        "model": config.llm.default_model,
        "max_steps": int(config.agent.max_steps),
        "timeout_seconds": request.limits.timeout_seconds,
        "tool_whitelist": request.tool_whitelist,
        "permission_profile": request.permission_profile,
        "max_model_responses": request.limits.max_model_responses,
        "max_tokens_including_cache": request.limits.max_tokens_including_cache,
    }
    # 只有显式开启分层截止时才写入 hash，默认配置保持既有复现协议。
    if request.limits.provider_attempt_timeout_seconds is not None:
        payload["provider_attempt_timeout_seconds"] = (
            request.limits.provider_attempt_timeout_seconds
        )
    if request.limits.provider_stream_idle_timeout_seconds is not None:
        payload["provider_stream_idle_timeout_seconds"] = (
            request.limits.provider_stream_idle_timeout_seconds
        )
    digest = hashlib.sha256(
        json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")
    ).hexdigest()[:16]
    git = git_info(root or _PROJECT_ROOT)
    return {
        "python_executable": sys.executable,
        "python_version": platform.python_version(),
        "platform": platform.platform(),
        "environment_type": environment_type,
        "git_available": git["git_available"],
        "git_commit": git["git_commit"],
        "git_dirty": git["git_dirty"],
        "model": config.llm.default_model,
        "max_model_responses": request.limits.max_model_responses,
        "max_tokens_including_cache": request.limits.max_tokens_including_cache,
        "case_id": request.case_id,
        "case_version": str(request.case_version) if request.case_version is not None else None,
        "config_hash": digest,
    }


# 在独立 workspace 运行 Agent，把会话与诊断写入外部 control_dir。
async def _drive(request: WorkerRequest, control_dir: Path) -> AgentRunArtifact:
    config = get_config()
    if request.limits.max_steps is not None:
        config.agent.max_steps = request.limits.max_steps

    # Worker 明确绑定 task workspace；cwd 只是进程启动参数，不是 Runtime 的事实来源
    workspace = require_workspace(request.workspace)
    if workspace is None:  # pragma: no cover - request schema 已要求 workspace
        raise ValueError("eval worker requires an explicit workspace")
    store = SessionStore(control_dir / "sessions")
    bus = EventBus()
    # Bash 只快照 Agent workspace；诊断元数据固定写在外部控制目录。
    diagnostics = ExecutionDiagnostics(control_dir / ".eval_execution_diagnostics.jsonl")
    await diagnostics.start()
    diagnostics.subscribe(bus)
    trace_writer: TraceWriter | None = None
    run_ids: list[str] = []
    outputs: list[str] = []
    statuses: list[str] = []
    reasons: list[str | None] = []
    execution_fact = {
        "execution_outcome": "UNKNOWN",
        "root_cause": "UNKNOWN",
        "score_status": "NOT_SCORED",
    }
    t0 = time.monotonic()
    try:
        provider, scripted_provider = _make_provider(config.llm.default_model)
        scripted_provider_instance = provider if scripted_provider else None
        # C2 Permission：case 声明 profile 时挂真实 PermissionManager 与确定性 responder；
        # 无 profile 保持 None（隔离 workspace 内工具自动放行，不挂起、无权限事件）。
        permission_manager = None
        if request.permission_profile is not None:
            profile = PermissionProfile.model_validate(request.permission_profile)
            permission_manager, responder = build_permission_setup(profile)
            if responder is not None:
                bus.subscribe(responder)
        elif config.permission.mode is PermissionMode.FULL_ACCESS:
            # 评测无人值守时稍后绑定 session 级 Full Access；默认 Ask 保持旧用例零差异。
            permission_manager = PermissionManager()

        sid = f"sess-{uuid.uuid4().hex[:12]}"
        session = Session(
            id=sid,
            mode="one_shot",
            status="active",
            title=request.turns[0][:40],
            created_at=_now(),
            updated_at=_now(),
            workspace_path=str(workspace),
        )
        store.write_meta(session)
        if permission_manager is not None and config.permission.mode is PermissionMode.FULL_ACCESS:
            permission_manager.set_mode(session.id, PermissionMode.FULL_ACCESS)

        # payload trace（T3 评测基建）：开关打开时挂 LLM 载荷 trace——记录每次 chat 的完整请求
        # 消息，是 system-reminder 注入（写后/A2/doom）唯一的载荷证据；单文件跨 run 追加，
        # 路径随 artifact 回传并在 trial 落盘阶段归集进 artifact_dir。
        # trace 基建自 2026-09-13 起归 eval 层自有（payload_trace.py），AgentRunner 不再感知。
        if request.payload_trace:
            trace_writer = TraceWriter(store.runs_dir(sid) / "payload_trace.jsonl")
            await trace_writer.start()
            provider = TracingProvider(provider, trace_writer, include_payload=True)
        provider = DiagnosticProvider(
            provider,
            diagnostics,
            attempt_timeout_seconds=request.limits.provider_attempt_timeout_seconds,
            stream_idle_timeout_seconds=request.limits.provider_stream_idle_timeout_seconds,
            max_model_responses=request.limits.max_model_responses,
            max_tokens_including_cache=request.limits.max_tokens_including_cache,
            prompt_evidence=_prompt_evidence_for_diagnostics(request),
        )
        runner = AgentRunner(
            config,
            bus=bus,
            provider=provider,
            permission_manager=permission_manager,
        )
        for turn in request.turns:
            # 多轮复用同一 session thread：先把本轮用户输入写入 thread，再交给真实 run_and_capture
            store.append_message(sid, "user", turn)
            run_id = new_run_id()
            outcome = await runner.run_and_capture(
                turn,
                run_id=run_id,
                session=session,
                store=store,
                system_prompt_override=request.system_prompt_override,
                tool_whitelist=request.tool_whitelist,
            )
            run_ids.append(run_id)
            outputs.append(outcome.result)
            statuses.append(outcome.status)
            reasons.append(outcome.reason)
        execution_fact = infer_execution_fact(
            agent_status=statuses[-1] if statuses else "unknown",
            agent_reason=reasons[-1] if reasons else None,
            diagnostics=summarize_diagnostics(diagnostics.path),
        )
        if scripted_provider:
            # 脚本化 Provider 的请求快照留在外部控制目录，便于离线断言且不污染补丁。
            assert scripted_provider_instance is not None
            (control_dir / "offline_provider_requests.json").write_text(
                json.dumps(scripted_provider_instance.requests, ensure_ascii=False),
                encoding="utf-8",
            )
    finally:
        try:
            if trace_writer is not None:
                await trace_writer.stop()
        finally:
            await diagnostics.stop(
                outcome=execution_fact["execution_outcome"],
                root_cause=execution_fact["root_cause"],
                score_status=execution_fact["score_status"],
            )
    elapsed = time.monotonic() - t0

    events_paths = [str(store.runs_dir(sid) / rid / "events.jsonl") for rid in run_ids]
    return AgentRunArtifact(
        run_ids=run_ids,
        agent_status=statuses[-1] if statuses else "unknown",
        reason=reasons[-1],
        outputs=outputs,
        events_paths=events_paths,
        workspace=str(workspace),
        elapsed_seconds=elapsed,
        runtime=collect_runtime_metadata(request, config, root=workspace),
        payload_trace_path=(
            str(store.runs_dir(sid) / "payload_trace.jsonl") if trace_writer is not None else None
        ),
        execution_outcome=execution_fact["execution_outcome"],
        execution_root_cause=execution_fact["root_cause"],
        execution_diagnostics_path=str(diagnostics.path),
    )


# 读取父进程控制请求，运行 worker 并在异常退出时写入外部安全 marker。
def main(req_path: Path, res_path: Path) -> None:
    # worker 子进程 cwd 是隔离 workspace，凭据必须来自与 cwd 无关的可信来源。
    # 走统一解析器（显式 KAMA_ENV_FILE → ~/.kama/.env → 开发态源码根），不再硬绑项目根 .env。
    load_runtime_environment()
    data = json.loads(req_path.read_text(encoding="utf-8"))
    request = WorkerRequest.from_dict(data)
    try:
        control_dir = req_path.parent
        artifact = asyncio.run(_drive(request, control_dir))
        res_path.write_text(artifact.model_dump_json(), encoding="utf-8")
    except BaseException as exc:
        _write_worker_exception_marker(
            req_path.parent,
            Path(request.workspace),
            exc,
            req_path.parent / "sessions",
        )
        raise


if __name__ == "__main__":
    if len(sys.argv) != 3:
        print(
            "usage: python -m evals.kama_eval.worker <request.json> <result.json>",
            file=sys.stderr,
        )
        raise SystemExit(2)
    main(Path(sys.argv[1]), Path(sys.argv[2]))
