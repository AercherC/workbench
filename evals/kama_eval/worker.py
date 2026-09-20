"""
Eval Agent 执行子进程。

职责：在隔离的 trial workspace 中以独立进程运行真实 AgentRunner，逐轮驱动用例并产出落盘产物。
架构位置：位于 Eval 执行支撑层，由 DirectSubprocessAgentAdapter 以子进程方式拉起。
主要流程：读 request.json，构造 SessionStore/Session/Runner，逐轮 run_and_capture，
写出 AgentRunArtifact 到 result.json。

注意：本模块不切换主进程 cwd（cwd 由适配层在子进程层面设置），也复用真实
AgentRunner，不改动 Agent 核心。
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import platform
import sys
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path

from evals.kama_eval.git_meta import git_info
from evals.kama_eval.payload_trace import TraceWriter, TracingProvider
from evals.kama_eval.permission_profile import build_permission_setup
from evals.kama_eval.schema import AgentRunArtifact, PermissionProfile, TrialLimits
from kama_claude.core.config import KamaConfig, get_config
from kama_claude.core.config_loader import load_runtime_environment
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
        permission_profile: dict | None = None,
        payload_trace: bool = False,
    ) -> None:
        self.turns = turns
        self.workspace = workspace
        self.limits = limits or TrialLimits()
        self.tool_whitelist = tool_whitelist
        self.case_id = case_id
        self.case_version = case_version
        self.permission_profile = permission_profile
        # payload trace 开关（T3 评测基建）：默认关（产物体积），打开后记录 LLM 请求消息载荷
        self.payload_trace = payload_trace

    @classmethod
    def from_dict(cls, data: dict) -> WorkerRequest:
        limits_raw = data.get("limits") or {}
        limits = TrialLimits(
            max_steps=limits_raw.get("max_steps"),
            timeout_seconds=limits_raw.get("timeout_seconds", 180),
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
        )


def collect_runtime_metadata(
    request: WorkerRequest,
    config: KamaConfig,
    *,
    environment_type: str = "local",
    root: Path | None = None,
) -> dict[str, str | bool | None]:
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
    }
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
        "case_id": request.case_id,
        "case_version": str(request.case_version) if request.case_version is not None else None,
        "config_hash": digest,
    }


async def _drive(request: WorkerRequest) -> AgentRunArtifact:
    config = get_config()
    if request.limits.max_steps is not None:
        config.agent.max_steps = request.limits.max_steps

    provider = make_provider(config.llm.default_model)
    # Worker 明确绑定 task workspace；cwd 只是进程启动参数，不是 Runtime 的事实来源
    workspace = require_workspace(request.workspace)
    if workspace is None:  # pragma: no cover - request schema 已要求 workspace
        raise ValueError("eval worker requires an explicit workspace")
    store = SessionStore(workspace / ".eval_sessions")
    bus = EventBus()
    # C2 Permission：case 声明 permission_profile 时挂真实 PermissionManager + 确定性 responder；
    # 无 profile 保持 permission_manager=None（隔离 workspace 内工具自动放行，不挂起、无权限事件）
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
    trace_writer: TraceWriter | None = None
    if request.payload_trace:
        trace_writer = TraceWriter(store.runs_dir(sid) / "payload_trace.jsonl")
        await trace_writer.start()
        provider = TracingProvider(provider, trace_writer, include_payload=True)
    runner = AgentRunner(
        config, bus=bus, provider=provider,
        permission_manager=permission_manager,
    )

    run_ids: list[str] = []
    outputs: list[str] = []
    statuses: list[str] = []
    reasons: list[str | None] = []
    t0 = time.monotonic()
    try:
        for turn in request.turns:
            # 多轮复用同一 session thread：先把本轮用户输入写入 thread，再交给真实 run_and_capture
            store.append_message(sid, "user", turn)
            run_id = new_run_id()
            outcome = await runner.run_and_capture(
                turn,
                run_id=run_id,
                session=session,
                store=store,
                tool_whitelist=request.tool_whitelist,
            )
            run_ids.append(run_id)
            outputs.append(outcome.result)
            statuses.append(outcome.status)
            reasons.append(outcome.reason)
    finally:
        if trace_writer is not None:
            await trace_writer.stop()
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
            str(store.runs_dir(sid) / "payload_trace.jsonl")
            if trace_writer is not None
            else None
        ),
    )


def main(req_path: Path, res_path: Path) -> None:
    # worker 子进程 cwd 是隔离 workspace，凭据必须来自与 cwd 无关的可信来源。
    # 走统一解析器（显式 KAMA_ENV_FILE → ~/.kama/.env → 开发态源码根），不再硬绑项目根 .env。
    load_runtime_environment()
    data = json.loads(req_path.read_text(encoding="utf-8"))
    request = WorkerRequest.from_dict(data)
    artifact = asyncio.run(_drive(request))
    res_path.write_text(artifact.model_dump_json(), encoding="utf-8")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        print(
            "usage: python -m evals.kama_eval.worker <request.json> <result.json>",
            file=sys.stderr,
        )
        raise SystemExit(2)
    main(Path(sys.argv[1]), Path(sys.argv[2]))
