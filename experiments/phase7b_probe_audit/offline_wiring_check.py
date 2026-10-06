"""用脚本化 Provider 检查提示变体、权限拒绝与工具恢复接线。"""

from __future__ import annotations

import asyncio
import hashlib
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path
from typing import Any

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "src"))

from evals.coding_capability_v1.cli import CODING_TOOLS  # noqa: E402
from evals.coding_capability_v1.loader import discover_hc_v2_test_cases  # noqa: E402
from evals.coding_capability_v1.runner import run_trial  # noqa: E402
from evals.kama_eval.agent.direct_subprocess import (  # noqa: E402
    DirectSubprocessAgentAdapter,
    WorkerExecutionError,
)
from evals.kama_eval.environment.base import TrialEnvironment  # noqa: E402
from evals.kama_eval.execution_diagnostics import archive_workspace_diagnostics  # noqa: E402
from evals.kama_eval.recorder import save_artifact  # noqa: E402
from evals.kama_eval.schema import (  # noqa: E402
    EvalCase,
    PermissionProfile,
    ScriptedDecisionRule,
    TrialLimits,
    TrialResult,
    TurnSpec,
)
from evals.kama_eval.trace_eval import capture_run_artifacts  # noqa: E402

from kama_claude.core.bus.events import (  # noqa: E402
    PermissionDeniedEvent,
    PermissionGrantedEvent,
    ToolCallFailedEvent,
    ToolCallFinishedEvent,
    ToolCallStartedEvent,
)
from kama_claude.core.config import KamaConfig  # noqa: E402
from kama_claude.core.context import (  # noqa: E402
    DEFAULT_AGENT_SYSTEM_PROMPT,
    ExecutionContext,
    build_model_identity,
)
from kama_claude.core.events.bus import EventBus  # noqa: E402
from kama_claude.core.llm.types import LlmResponse, ToolCallBlock  # noqa: E402
from kama_claude.core.loop import AgentLoop  # noqa: E402
from kama_claude.core.permissions.manager import PermissionManager  # noqa: E402
from kama_claude.core.tools.builtin.bash import BashTool  # noqa: E402
from kama_claude.core.tools.builtin.read_file import ReadFileTool  # noqa: E402
from kama_claude.core.tools.builtin.write_file import WriteFileTool  # noqa: E402
from kama_claude.core.tools.registry import ToolRegistry  # noqa: E402


# 从项目现有离线回放模块载入 ScriptedProvider，不初始化网络 Provider。
def _load_scripted_provider() -> tuple[type[Any], str]:
    replay_path = ROOT / "tests" / "offline_replay.py"
    spec = importlib.util.spec_from_file_location("_phase7b_offline_replay", replay_path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot load offline replay helper: {replay_path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module.ScriptedProvider, module.OFFLINE_REPLAY_LABEL


# 跑一次不联网的 AgentLoop 回放并核对提示、拒绝、结果与恢复契约。
async def _run_check() -> dict[str, object]:
    scripted_provider_type, offline_label = _load_scripted_provider()
    variant = (Path(__file__).with_name("prompt_variant.txt")).read_text(encoding="utf-8").strip()
    expected_system_prefix = DEFAULT_AGENT_SYSTEM_PROMPT + "\n\n" + variant
    denied_call_id = "offline-probe-denied-bash"
    write_call_id = "offline-probe-write"
    read_call_id = "offline-probe-read"

    with tempfile.TemporaryDirectory(prefix="phase7b-probe-offline-") as temp_dir:
        workspace = Path(temp_dir)
        events: list[Any] = []
        bus = EventBus()
        permission_manager = PermissionManager(timeout_s=0)

        # 收集事件并自动回放明确的 deny_once / allow_once 用户决策。
        async def collect(event: Any) -> None:
            events.append(event)
            if getattr(event, "type", None) == "permission.requested":
                decision = "deny_once" if event.tool_name == "bash" else "allow_once"
                permission_manager.respond(event.tool_use_id, decision)

        bus.subscribe(collect)
        provider = scripted_provider_type(
            [
                LlmResponse(
                    stop_reason="tool_use",
                    tool_calls=[
                        ToolCallBlock(
                            id=denied_call_id,
                            name="bash",
                            input={"command": "echo this command must be denied"},
                        )
                    ],
                ),
                LlmResponse(
                    stop_reason="tool_use",
                    tool_calls=[
                        ToolCallBlock(
                            id=write_call_id,
                            name="write_file",
                            input={"path": "proof.txt", "content": "offline probe recovered"},
                        )
                    ],
                ),
                LlmResponse(
                    stop_reason="tool_use",
                    tool_calls=[
                        ToolCallBlock(
                            id=read_call_id,
                            name="read_file",
                            input={"path": "proof.txt"},
                        )
                    ],
                ),
                LlmResponse(stop_reason="end_turn", text="Offline wiring check complete."),
            ]
        )
        registry = ToolRegistry(workspace_root=workspace)
        registry.register(BashTool(workspace=workspace))
        registry.register(WriteFileTool(workspace=workspace))
        registry.register(ReadFileTool(workspace=workspace))
        loop = AgentLoop(
            provider,
            registry,
            bus,
            permission_manager=permission_manager,
            session_id="offline-probe-session",
            workspace=workspace,
        )
        context = ExecutionContext(
            run_id="offline-probe-run",
            goal="检查离线提示接线与工具拒绝后的恢复",
            max_steps=8,
            workspace_root=workspace,
            system_prompt_override=expected_system_prefix,
        )

        await loop.run(context)

        event_types = [getattr(event, "type", "") for event in events]
        failed = [event for event in events if isinstance(event, ToolCallFailedEvent)]
        denied = [event for event in events if isinstance(event, PermissionDeniedEvent)]
        granted = [event for event in events if isinstance(event, PermissionGrantedEvent)]
        started = [event for event in events if isinstance(event, ToolCallStartedEvent)]
        finished = [event for event in events if isinstance(event, ToolCallFinishedEvent)]

        assert context.status == "success", context.reason
        assert len(provider.requests) == 4
        systems = [request.get("system") for request in provider.requests]
        assert all(
            isinstance(system, str) and system.startswith(expected_system_prefix)
            for system in systems
        )
        assert provider.evaluation_mode == offline_label
        assert provider.evidence_metadata()["capability_score_eligible"] is False

        assert any(
            event.tool_use_id == denied_call_id and event.decision == "deny_once"
            for event in denied
        )
        assert any(
            event.tool_use_id == denied_call_id and event.error_class == "permission_denied"
            for event in failed
        )
        assert not any(event.tool_use_id == denied_call_id for event in started)

        denied_results: list[dict[str, Any]] = []
        messages = provider.requests[1].get("messages", [])
        for message in messages if isinstance(messages, list) else []:
            if not isinstance(message, dict) or not isinstance(message.get("content"), list):
                continue
            denied_results.extend(
                block
                for block in message["content"]
                if isinstance(block, dict)
                and block.get("type") == "tool_result"
                and block.get("tool_use_id") == denied_call_id
            )
        assert len(denied_results) == 1
        assert denied_results[0].get("is_error") is True

        assert any(
            event.tool_use_id == write_call_id and event.decision == "allow_once"
            for event in granted
        )
        assert sum(event.tool_name == "write_file" for event in finished) == 1
        assert sum(event.tool_name == "read_file" for event in finished) == 1
        assert not any(event.tool_name == "bash" for event in started)
        assert (workspace / "proof.txt").read_text(encoding="utf-8") == ("offline probe recovered")

        return {
            "status": "PASS",
            "provider": "tests/offline_replay.py::ScriptedProvider",
            "real_api_called": False,
            "offline_evaluation_mode": provider.evaluation_mode,
            "capability_score_eligible": provider.evidence_metadata()["capability_score_eligible"],
            "provider_requests": len(provider.requests),
            "system_requests_containing_variant": sum(
                isinstance(system, str) and variant in system for system in systems
            ),
            "denial_and_recovery_events": event_types,
            "denied_tool_started": any(event.tool_name == "bash" for event in started),
            "recovery_tools_finished": sorted(event.tool_name for event in finished),
            "verified_temporary_file": True,
        }


# 经 DirectSubprocessAgentAdapter 与 worker 子进程回放真实 AgentRunner 请求。
async def _run_worker_arm(system_prompt_override: str | None) -> dict[str, object]:
    variant = Path(__file__).with_name("prompt_variant.txt").read_text(encoding="utf-8").strip()
    chosen_prompt = (
        DEFAULT_AGENT_SYSTEM_PROMPT
        if system_prompt_override is None
        else DEFAULT_AGENT_SYSTEM_PROMPT + "\n\n" + variant
    )
    arm = "default" if system_prompt_override is None else "variant"
    case = EvalCase(
        id="PHASE7B_OFFLINE_WORKER",
        suite="phase7b-offline",
        turns=[TurnSpec(input="按离线脚本验证权限拒绝后仍可继续写入并读取文件。")],
        limits=TrialLimits(max_steps=8, timeout_seconds=30),
        permission_profile=PermissionProfile(
            scripted=[
                ScriptedDecisionRule(tool="bash", param_contains="must be denied", decision="deny"),
                ScriptedDecisionRule(tool="list_dir", decision="allow"),
                ScriptedDecisionRule(
                    tool="read_file",
                    param_contains=".eval_request.json",
                    decision="allow",
                ),
                ScriptedDecisionRule(
                    tool="bash",
                    param_contains="offline-check-control-files",
                    decision="allow",
                ),
                ScriptedDecisionRule(
                    tool="write_file", param_contains="proof.txt", decision="allow"
                ),
                ScriptedDecisionRule(
                    tool="read_file", param_contains="proof.txt", decision="allow"
                ),
            ]
        ),
    )
    with tempfile.TemporaryDirectory(prefix="phase7b-worker-prompt-") as temp_dir:
        temp_root = Path(temp_dir)
        workspace = temp_root / "workspace"
        workspace.mkdir()
        control_dir = temp_root / "control"
        control_dir.mkdir()
        environment = TrialEnvironment(
            workspace=workspace,
            control_dir=control_dir,
            env={"KAMA_TEST_LLM": "scripted"},
        )
        adapter = DirectSubprocessAgentAdapter(
            tool_whitelist=CODING_TOOLS,
            system_prompt_override=system_prompt_override,
            prompt_evidence={
                "experiment_id": "phase7b-offline-prompt-evidence",
                "arm": arm,
                "registered_prompt": chosen_prompt,
                "appendix_text": variant,
            },
        )
        artifact = await adapter.run(case, environment)
        worker_request = json.loads(
            (control_dir / "request.json").read_text(encoding="utf-8")
        )
        request_text = json.dumps(worker_request, ensure_ascii=False)
        assert variant not in request_text if arm == "default" else True
        assert "appendix_text" not in worker_request.get("prompt_evidence", {})
        model_identity = build_model_identity(str(artifact.runtime.get("model", "")))
        expected_prefix = (model_identity + "\n\n" if model_identity else "") + chosen_prompt
        provider_requests = json.loads(
            (control_dir / "offline_provider_requests.json").read_text(encoding="utf-8")
        )
        diagnostics = [
            json.loads(line)
            for line in Path(artifact.execution_diagnostics_path)
            .read_text(encoding="utf-8")
            .splitlines()
            if line.strip()
        ]
        prompt_evidence = [
            row for row in diagnostics if row.get("record_type") == "prompt_evidence"
        ]
        events = [
            json.loads(line)
            for line in Path(artifact.events_paths[0]).read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        systems = [row.get("system") for row in provider_requests]
        assert artifact.agent_status == "success", artifact.reason
        assert len(provider_requests) == 7
        assert len(prompt_evidence) == len(provider_requests)
        assert all(
            row.get("arm") == arm
            and row.get("experiment_id") == "phase7b-offline-prompt-evidence"
            and row.get("system_prompt_sha256")
            and row.get("pre_registered_prompt_sha256")
            == hashlib.sha256(chosen_prompt.encode("utf-8")).hexdigest()
            and row.get("registered_prompt_present") is True
            and row.get("pre_registered_appendix_sha256")
            == hashlib.sha256(variant.encode("utf-8")).hexdigest()
            and row.get("appendix_present") is (arm == "variant")
            and row.get("appendix_occurrence_count") == (1 if arm == "variant" else 0)
            and row.get("run_id") == artifact.run_ids[0]
            and isinstance(row.get("step"), int)
            and not any(
                key in row for key in ("system", "prompt", "registered_prompt", "appendix_text")
            )
            for row in prompt_evidence
        ), (
            "per-request prompt evidence did not match the registered arm "
            "without retaining prompt text"
        )
        prefix_matches = [
            isinstance(system, str) and system.startswith(expected_prefix) for system in systems
        ]
        assert all(prefix_matches), {
            "expected_prefix_length": len(expected_prefix),
            "expected_prefix_sha256": hashlib.sha256(expected_prefix.encode("utf-8")).hexdigest(),
            "actual_system_lengths": [
                len(system) if isinstance(system, str) else None for system in systems
            ],
            "actual_system_sha256": [
                hashlib.sha256(system.encode("utf-8")).hexdigest()
                if isinstance(system, str)
                else None
                for system in systems
            ],
        }
        assert len({row.get("run_id") for row in provider_requests}) == 1
        assert all(row.get("run_id") == artifact.run_ids[0] for row in provider_requests)
        assert all(
            isinstance(system, str) and system.count(variant) == (1 if arm == "variant" else 0)
            for system in systems
        )

        workspace_files = [path for path in workspace.rglob("*") if path.is_file()]
        assert not (workspace / ".eval_sessions").exists()
        assert not any(
            path.name in {
                "request.json",
                "result.json",
                "offline_provider_requests.json",
                ".eval_request.json",
                ".eval_result.json",
            }
            for path in workspace_files
        )
        assert all(variant.encode("utf-8") not in path.read_bytes() for path in workspace_files)
        diagnostics_text = Path(artifact.execution_diagnostics_path).read_text(encoding="utf-8")
        assert variant not in diagnostics_text

        # 验证 SessionStore 位于 workspace 外时，事件仍在 workspace 清理前归档成功。
        artifact_dir = temp_root / "artifacts"
        trial_result = TrialResult(
            case_id=case.id,
            repeat_index=0,
            status="pass",
            agent_status=artifact.agent_status,
            agent_reason=artifact.reason,
        )
        save_artifact(artifact, artifact_dir)
        capture_run_artifacts(artifact, artifact_dir, environment, case, trial_result)
        archived_events = artifact_dir / "runs" / artifact.run_ids[0] / "events.jsonl"
        assert archived_events.is_file()
        assert archived_events.read_bytes() == Path(artifact.events_paths[0]).read_bytes()

        tool_results = [
            block
            for request in provider_requests
            for message in request.get("messages", [])
            if isinstance(message, dict) and isinstance(message.get("content"), list)
            for block in message["content"]
            if isinstance(block, dict) and block.get("type") == "tool_result"
        ]
        assert all(variant not in str(block.get("content", "")) for block in tool_results)

        denied_id = "phase7b-offline-denied-bash"
        event_types = [row.get("type") for row in events]
        assert any(
            row.get("type") == "permission.denied" and row.get("tool_use_id") == denied_id
            for row in events
        )
        assert any(
            row.get("type") == "tool.call_failed"
            and row.get("tool_use_id") == denied_id
            and row.get("error_class") == "permission_denied"
            for row in events
        )
        assert any(
            row.get("type") == "tool.call_started"
            and row.get("tool_use_id") == "phase7b-offline-read-control-request"
            for row in events
        )
        assert any(
            row.get("type") == "tool.call_failed"
            and row.get("tool_use_id") == "phase7b-offline-read-control-request"
            for row in events
        )
        assert any(
            row.get("type") == "tool.call_finished"
            and row.get("tool_use_id") == "phase7b-offline-bash-control-check"
            and row.get("exit_code") == 0
            for row in events
        )
        assert not any(
            row.get("type") == "tool.call_started" and row.get("tool_use_id") == denied_id
            for row in events
        )
        assert (
            sum(
                row.get("type") == "tool.call_finished" and row.get("tool_name") == "write_file"
                for row in events
            )
            == 1
        )
        assert (
            sum(
                row.get("type") == "tool.call_finished" and row.get("tool_name") == "read_file"
                for row in events
            )
            == 1
        )
        denial_messages = provider_requests[4].get("messages", [])
        denial_results = [
            block
            for message in denial_messages
            if isinstance(message, dict)
            for block in message.get("content", [])
            if isinstance(message.get("content"), list)
            if isinstance(block, dict)
            and block.get("type") == "tool_result"
            and block.get("tool_use_id") == denied_id
        ]
        assert len(denial_results) == 1 and denial_results[0].get("is_error") is True
        assert (workspace / "proof.txt").read_text(encoding="utf-8") == ("offline probe recovered")

        return {
            "status": "PASS",
            "path": "DirectSubprocessAgentAdapter -> worker -> AgentRunner -> ScriptedProvider",
            "real_api_called": False,
            "prompt_arm": "default" if system_prompt_override is None else "variant",
            "provider_requests": len(provider_requests),
            "requests_with_expected_system_prefix": sum(
                isinstance(system, str) and system.startswith(expected_prefix) for system in systems
            ),
            "all_requests_share_one_run_id": True,
            "permission_denial_and_tool_result_verified": True,
            "subsequent_write_and_read_finished": True,
            "per_request_prompt_hash_and_appendix_verified": True,
            "prompt_text_absent_from_diagnostics": True,
            "control_files_outside_workspace": True,
            "workspace_files_and_tool_results_variant_free": True,
            "workspace_read_list_bash_checks_passed": True,
            "external_session_events_archived": True,
            "proof_file_verified": True,
            "event_types": event_types,
            "system_sha256": [
                hashlib.sha256(system.encode("utf-8")).hexdigest() for system in systems
            ],
        }


# 超时路径在 workspace 清理前归档已回报用量和未评分部分补丁。
async def _check_partial_timeout_archive() -> dict[str, object]:
    loaded = next(item for item in discover_hc_v2_test_cases() if item.case.case_id == "HC02")
    usage_record = {
        "schema_version": 2,
        "record_type": "activity",
        "phase": "provider",
        "event": "llm.usage",
        "run_id": "offline-run",
        "input_tokens": 11,
        "output_tokens": 7,
        "cache_read_tokens": 5,
        "cache_creation_tokens": 2,
        "token_usage_complete": True,
    }

    class InterruptedAdapter:
        # 诊断写到控制目录，模拟 worker 的超时前用量与未闭合 provider 阶段。
        async def run(self, case: EvalCase, env: TrialEnvironment) -> Any:
            (env.workspace / "offline-partial.txt").write_text("partial edit\n", encoding="utf-8")
            assert env.control_dir is not None
            diagnostic_path = env.control_dir / ".eval_execution_diagnostics.jsonl"
            rows = [
                {
                    "schema_version": 2,
                    "record_type": "phase.started",
                    "phase": "provider",
                    "phase_id": "provider:offline:4",
                    "outcome": "IN_FLIGHT",
                    "run_id": "offline-run",
                    "step": 4,
                },
                usage_record,
            ]
            diagnostic_path.write_text(
                "".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8"
            )
            raise WorkerExecutionError(
                "offline timeout",
                execution_outcome="TRIAL_WALL_TIMEOUT",
                root_cause="UNKNOWN",
            )

    with tempfile.TemporaryDirectory(prefix="phase7b-partial-archive-") as temp_dir:
        out = Path(temp_dir) / "trial"
        result = await run_trial(loaded, InterruptedAdapter(), out, 0)
        trial_root = out / "HC02" / "trial-1"
        usage = json.loads((trial_root / "token_usage.json").read_text(encoding="utf-8"))
        patch_manifest = json.loads(
            (trial_root / "partial_patch_manifest.json").read_text(encoding="utf-8")
        )
        patch = (trial_root / "patch.diff").read_text(encoding="utf-8")
        assert result.score_status == "NOT_SCORED"
        assert usage["input_tokens"] == 11 and usage["total_tokens_including_cache"] == 25
        assert usage["pending_provider_response"] is True
        assert usage["token_usage_complete"] is False
        assert patch_manifest["status"] == "UNSCORED_PARTIAL_PATCH"
        assert patch_manifest["complete"] is False
        assert "offline-partial.txt" in patch_manifest["added_files"]
        assert "offline-partial.txt" in patch
        assert (trial_root / "partial_events.jsonl").is_file()

        # 资源上限可没有能力分数，但已结束且用量齐全的响应仍应记为完整。
        complete_workspace = Path(temp_dir) / "complete-usage-workspace"
        complete_workspace.mkdir()
        complete_control = Path(temp_dir) / "complete-usage-control"
        complete_control.mkdir()
        (complete_control / ".eval_execution_diagnostics.jsonl").write_text(
            json.dumps(usage_record) + "\n", encoding="utf-8"
        )
        complete_dir = Path(temp_dir) / "complete-usage-artifacts"
        complete_usage = archive_workspace_diagnostics(
            complete_workspace,
            complete_dir,
            WorkerExecutionError(
                "offline resource limit",
                execution_outcome="TOKEN_LIMIT",
                root_cause="EVALUATION",
            ),
            control_dir=complete_control,
        )
        saved_usage = json.loads((complete_dir / "token_usage.json").read_text(encoding="utf-8"))
        assert complete_usage["execution_outcome"] == "TOKEN_LIMIT"
        assert saved_usage["token_usage_complete"] is True

        runner_path = Path(__file__).with_name("run_prompt_ab_repeat2.py")
        spec = importlib.util.spec_from_file_location("_phase7b_repeat2_offline", runner_path)
        if spec is None or spec.loader is None:
            raise RuntimeError("repeat2 runner is unavailable for the manifest check")
        runner_module = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = runner_module
        spec.loader.exec_module(runner_module)
        interrupted_state: dict[str, Any] = {"trials": [{"usage": usage}]}
        runner_module._refresh_total_usage(interrupted_state)
        manifest_usage = interrupted_state["usage"]
        assert manifest_usage["total_tokens_including_cache"] == 25
        assert manifest_usage["pending_provider_response"] is True
        assert manifest_usage["token_usage_complete"] is False

    return {
        "status": "PASS",
        "real_api_called": False,
        "partial_tokens_preserved": 25,
        "pending_usage_marked_incomplete": True,
        "interrupted_manifest_keeps_known_tokens": 25,
        "interrupted_manifest_stays_incomplete": True,
        "partial_patch_archived_before_cleanup": True,
        "resource_not_scored_usage_can_be_complete": True,
    }


# 分别启动创建/恢复进程，验证磁盘 checkpoint 的真实跨进程审批接管。
def _run_cross_process_recovery() -> dict[str, object]:
    helper = Path(__file__).with_name("offline_checkpoint_recovery.py")
    variant = Path(__file__).with_name("prompt_variant.txt").read_text(encoding="utf-8").strip()
    expected_override = DEFAULT_AGENT_SYSTEM_PROMPT + "\n\n" + variant
    model_identity = build_model_identity(KamaConfig().llm.default_model)
    expected_prefix = (model_identity + "\n\n" if model_identity else "") + expected_override
    environment = dict(os.environ)
    environment["PYTHONPATH"] = os.pathsep.join(
        [str(ROOT), str(ROOT / "src"), environment.get("PYTHONPATH", "")]
    ).rstrip(os.pathsep)
    with tempfile.TemporaryDirectory(prefix="phase7b-checkpoint-recovery-") as temp_dir:
        root = Path(temp_dir)
        (root / "workspace").mkdir()
        sessions_root = root / "sessions"
        sessions_root.mkdir()
        sid = "sess-" + uuid.uuid4().hex[:12]
        run_id = "phase7b-recovery-" + uuid.uuid4().hex[:8]
        checkpoint_path = sessions_root / sid / "runs" / run_id / "run_state.json"
        command = [sys.executable, str(helper), "create", str(root), sid, run_id, "-"]
        creationflags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
        process_a = subprocess.Popen(
            command,
            cwd=ROOT,
            env=environment,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            creationflags=creationflags,
        )
        deadline = time.monotonic() + 20
        checkpoint: dict[str, Any] | None = None
        try:
            while time.monotonic() < deadline:
                if checkpoint_path.is_file():
                    checkpoint = json.loads(checkpoint_path.read_text(encoding="utf-8"))
                    if checkpoint.get("execution_phase") == "waiting_permission":
                        break
                if process_a.poll() is not None:
                    _stdout, stderr = process_a.communicate()
                    raise RuntimeError(
                        "checkpoint creator exited before waiting permission: "
                        f"rc={process_a.returncode}; "
                        f"stderr={stderr.decode(errors='replace')[-1200:]}"
                    )
                time.sleep(0.05)
            if checkpoint is None or checkpoint.get("execution_phase") != "waiting_permission":
                raise RuntimeError("persistent checkpoint did not reach waiting_permission")
            assert checkpoint.get("system_prompt_override") == expected_override
            pending = checkpoint.get("pending_tool")
            assert isinstance(pending, dict)
            assert pending.get("tool_name") == "write_file"
            tool_use_id = str(pending.get("tool_use_id", ""))
            assert tool_use_id
            process_a.kill()
            process_a.communicate(timeout=5)
        finally:
            if process_a.poll() is None:
                process_a.kill()
                process_a.communicate(timeout=5)

        created_requests = json.loads(
            (root / "process_a_requests.json").read_text(encoding="utf-8")
        )
        assert len(created_requests) == 1
        assert created_requests[0].get("run_id") == run_id
        assert str(created_requests[0].get("system", "")).startswith(expected_prefix)

        resume = subprocess.run(
            [sys.executable, str(helper), "resume", str(root), sid, run_id, tool_use_id],
            cwd=ROOT,
            env=environment,
            capture_output=True,
            text=True,
            timeout=25,
            creationflags=creationflags,
            check=False,
        )
        if resume.returncode != 0:
            raise RuntimeError(
                f"recovery process failed rc={resume.returncode}: {resume.stderr[-1200:]}"
            )
        resumed = json.loads((root / "process_b_outcome.json").read_text(encoding="utf-8"))
        resumed_requests = json.loads(
            (root / "process_b_requests.json").read_text(encoding="utf-8")
        )
        assert resumed.get("restored") == 1
        if resumed.get("status") != "success":
            failed_events = [
                {
                    "type": row.get("type"),
                    "reason": row.get("reason"),
                    "error_class": row.get("error_class"),
                }
                for row in (
                    json.loads(line)
                    for line in (sessions_root / sid / "runs" / run_id / "events.jsonl")
                    .read_text(encoding="utf-8")
                    .splitlines()
                    if line.strip()
                )
                if row.get("type") in {"llm.error", "tool.call_failed", "run.finished"}
            ]
            raise AssertionError(
                {
                    "outcome": resumed,
                    "provider_request_count": len(resumed_requests),
                    "provider_request_system_prefix_matches": [
                        str(row.get("system", "")).startswith(expected_prefix)
                        for row in resumed_requests
                    ],
                    "resume_stderr_tail": resume.stderr[-1600:],
                    "failure_events": failed_events,
                }
            )
        assert resumed.get("ack_status") == "accepted"
        assert len(resumed_requests) == 2
        assert all(row.get("run_id") == run_id for row in resumed_requests)
        assert all(
            str(row.get("system", "")).startswith(expected_prefix) for row in resumed_requests
        )
        assert (root / "workspace" / "recovery-marker.txt").read_text(
            encoding="utf-8"
        ) == "restored"

        events_path = sessions_root / sid / "runs" / run_id / "events.jsonl"
        events = [
            json.loads(line)
            for line in events_path.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        assert (
            sum(
                row.get("type") == "tool.call_finished" and row.get("tool_use_id") == tool_use_id
                for row in events
            )
            == 1
        )
        finished = [row for row in events if row.get("type") == "run.finished"]
        assert len(finished) == 1 and finished[0].get("run_id") == run_id

        return {
            "status": "PASS",
            "mode": "cross_process_checkpoint_restore",
            "process_a_checkpoint_phase": checkpoint.get("execution_phase"),
            "process_a_run_id": run_id,
            "process_b_restored_runs": resumed.get("restored"),
            "checkpoint_kept_prompt_override": True,
            "resumed_provider_request_contains_variant": True,
            "tool_finished_once_after_restore": True,
            "run_finished_once": True,
        }


# 保留旧的 AgentLoop 级断言，并补齐正式 worker、同 run 续行与进程恢复证据。
async def _run_all_checks() -> dict[str, object]:
    existing_loop = await _run_check()
    default_arm = await _run_worker_arm(None)
    variant = Path(__file__).with_name("prompt_variant.txt").read_text(encoding="utf-8").strip()
    variant_arm = await _run_worker_arm(DEFAULT_AGENT_SYSTEM_PROMPT + "\n\n" + variant)
    recovery = await asyncio.to_thread(_run_cross_process_recovery)
    partial_archive = await _check_partial_timeout_archive()
    return {
        "status": "PASS",
        "real_api_called": False,
        "existing_agentloop_replay": existing_loop,
        "formal_worker_default_arm": default_arm,
        "formal_worker_variant_arm": variant_arm,
        "cross_process_checkpoint_recovery": recovery,
        "partial_timeout_archive": partial_archive,
        "same_run_continuation_distinguished": (
            default_arm["all_requests_share_one_run_id"]
            and variant_arm["all_requests_share_one_run_id"]
            and recovery["mode"] == "cross_process_checkpoint_restore"
            and default_arm["per_request_prompt_hash_and_appendix_verified"]
            and variant_arm["per_request_prompt_hash_and_appendix_verified"]
            and partial_archive["status"] == "PASS"
        ),
    }


# 运行固定离线回放并只输出摘要、hash 与事件类型，不输出凭据或提示全文。
def main() -> None:
    print(json.dumps(asyncio.run(_run_all_checks()), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
