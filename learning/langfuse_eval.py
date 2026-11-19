"""Nanobot 原生 SDK 与 Langfuse v5 评测入口。

离线模式使用本机脚本服务验证 SDK 工具闭环、OpenInference 和 OTLP 导出；
real 模式仅在显式预算参数齐全且本机 Langfuse 可连接时读取评测凭据。
"""

from __future__ import annotations

import argparse
import asyncio
import dataclasses
import gzip
import hashlib
import json
import logging
import os
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from nanobot.agent.hook import AgentHook
    from learning.task_environment import TaskEnvironment

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_RUN_ROOT = Path(r"D:\code\nanobot-runs\langfuse-native-20261023")
BASELINE_ROOT = Path(r"D:\code\nanobot-runs\inspect-baseline-20261022")
REFERENCE_ROOT = DEFAULT_RUN_ROOT / "fixtures-v2" / "20261023T040106479866Z" / "workspaces"
GRADER_PATH = DEFAULT_RUN_ROOT / "graders" / "grade_v4.py"
GRADER_VERSION = "v4"
TASK_IDS = ("task-001", "task-002", "task-003")
TASK_FILES = {"task-001": "src/totals.py", "task-002": "src/limits.py", "task-003": "src/assignment.py"}
MODEL_ID = "deepseek-flash"
REAL_API_BASE = "https://api.deepseek.com"
MAX_TOOL_ITERATIONS = 4
MAX_COMPLETION_TOKENS_PER_REQUEST = 4096
GRADER_TIMEOUT_SECONDS = 300  # 包含参考对照和候选代码的两组限时阶段。
PRICING_DATE = "2026-10-23"
INPUT_PEAK_USD_PER_MILLION = 0.30
OUTPUT_PEAK_USD_PER_MILLION = 1.20
PRICING_SOURCE = "https://api-docs.deepseek.com/quick_start/pricing/"


def _utc_id() -> str:
    """生成仅用于本地证据目录的 UTC 时间戳。"""
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")


def _sha256(value: bytes) -> str:
    """为请求体或输出生成不泄露正文的内容摘要。"""
    return hashlib.sha256(value).hexdigest()


def _write_json(path: Path, value: Any) -> None:
    """以 UTF-8 写出结构化证据，不复制运行凭据。"""
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, default=str) + "\n", encoding="utf-8")

def _persist_trial_result(run_root: Path, output: dict[str, Any]) -> str:
    """为每个 trial 单独保存结果，避免后端不可用时丢失验收和用量证据。"""
    trial_id = str(output["trial_id"])
    if not re.fullmatch(r"[A-Za-z0-9._-]+", trial_id):
        raise ValueError("trial_id contains characters not allowed in evidence filenames")
    trials_dir = run_root / "trials"
    trials_dir.mkdir(parents=True, exist_ok=True)
    path = trials_dir / f"{trial_id}.json"
    if path.exists():
        raise FileExistsError(path)
    output["evidence_path"] = str(path)
    _write_json(path, output)
    return str(path)

def _usage_dict(usage: Any) -> dict[str, Any] | None:
    """读取 SDK 运行级用量一次；缺失时保留 null，不以零代替未知。"""
    if usage is None:
        return None
    if hasattr(usage, "to_dict"):
        return usage.to_dict()
    if dataclasses.is_dataclass(usage):
        value = dataclasses.asdict(usage)
        source = getattr(usage, "source", None)
        if source is not None:
            value["source"] = source
        return value
    if hasattr(usage, "model_dump"):
        return usage.model_dump()
    return {key: getattr(usage, key) for key in dir(usage) if not key.startswith("_") and not callable(getattr(usage, key))}


def _usage_source(usage: dict[str, Any] | None) -> str:
    """保留 SDK 已标注的来源；来源缺失时不把非空用量冒充为报告值。"""
    if usage is None:
        return "unknown"
    source = usage.get("source")
    return source if source in {"reported", "estimated", "mixed"} else "unknown"


def _safe_proxy_environment() -> None:
    """令云端模型请求和本机 fixture 直连，不继承进程级 HTTP 代理。"""
    for key in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"):
        os.environ.pop(key, None)
    os.environ["NO_PROXY"] = "*"
    os.environ["no_proxy"] = "*"


def _clear_langfuse_provider_switch() -> None:
    """确保 Nanobot 仍使用原始 OpenAI SDK 客户端，由 OpenInference 单独插桩。"""
    os.environ.pop("LANGFUSE_SECRET_KEY", None)


def _make_nanobot_config(
    *,
    path: Path,
    workspace: Path,
    api_base: str,
    api_key: str,
    max_tokens: int,
    eval_python: Path,
    host_exec: bool = True,
) -> None:
    """生成外部临时配置；模型连接、工具目录和解释器均由参数明确限定。"""
    config = {
        "agents": {
            "defaults": {
                "workspace": str(workspace),
                "model": MODEL_ID,
                "provider": "deepseek",
                "max_tokens": max_tokens,
                "temperature": 0,
                "reasoning_effort": "none",
                "provider_retry_mode": "standard",
                "max_tool_iterations": MAX_TOOL_ITERATIONS,
                "api": {"supported_apis": ["chat_completions"], "preferred_api": "chat_completions"},
            }
        },
        "providers": {
            "deepseek": {
                "api_key": api_key,
                "api_base": api_base,
            }
        },
        "tools": {
            "exec": {"enable": host_exec, "path_prepend": str(eval_python.parent), "max_runtime": 120},
            "web": {"enable": False},
            "restrict_to_workspace": True,
            "mcp_servers": {},
        },
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(config, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _copy_initial(task_id: str, workspace: Path, workspace_root: Path) -> None:
    """只在本次唯一证据目录内重建题目初态，避免 trial 共享文件修改。"""
    resolved_root = workspace_root.resolve()
    resolved_workspace = workspace.resolve()
    if not resolved_workspace.is_relative_to(resolved_root) or resolved_workspace == resolved_root:
        raise ValueError("workspace must be a child of this run's workspace directory")
    if workspace.exists():
        if workspace.is_symlink():
            raise ValueError("refusing to replace a symlink workspace")
        shutil.rmtree(workspace)
    source = BASELINE_ROOT / "tasks" / task_id / "initial"
    shutil.copytree(source, workspace)


def _grade(
    task_id: str,
    workspace: Path,
    *,
    public_timeout_seconds: float = 120.0,
    hidden_timeout_seconds: float = 10.0,
) -> dict[str, Any]:
    """只接受 v4 结构化结果；候选超时由 grader 内部的对照阶段定性。"""
    eval_python = DEFAULT_RUN_ROOT / ".venv" / "Scripts" / "python.exe"
    command = [
        str(eval_python),
        str(GRADER_PATH),
        "--task-id",
        task_id,
        "--workspace",
        str(workspace),
        "--baseline-root",
        str(BASELINE_ROOT),
        "--reference-root",
        str(REFERENCE_ROOT),
        "--public-timeout-seconds",
        str(public_timeout_seconds),
        "--hidden-timeout-seconds",
        str(hidden_timeout_seconds),
    ]

    def output_text(value: str | bytes | None) -> str:
        """兼容 subprocess.TimeoutExpired 的 bytes 输出并保留原始原因。"""
        if isinstance(value, bytes):
            return value.decode("utf-8", errors="replace")
        return value or ""

    def invalid_result(reason: str, *, error_type: str, exit_code: int | None = None, stdout: str | bytes | None = None, stderr: str | bytes | None = None) -> dict[str, Any]:
        """把 grader 自身故障与合法的任务验收失败分开保存。"""
        return {
            "grader_status": "invalid",
            "passed": None,
            "grader_error_type": error_type,
            "grader_reason": reason,
            "grader_exit_code": exit_code,
            "grader_stdout_tail": output_text(stdout)[-4000:],
            "grader_stderr_tail": output_text(stderr)[-4000:],
        }

    if not GRADER_PATH.is_file():
        return invalid_result(
            f"grader script does not exist: {GRADER_PATH}",
            error_type="grader_missing",
        )
    try:
        proc = subprocess.run(
            command,
            cwd=workspace,
            text=True,
            encoding="utf-8",
            errors="replace",
            capture_output=True,
            timeout=GRADER_TIMEOUT_SECONDS,
            check=False,
        )
    except subprocess.TimeoutExpired as error:
        return invalid_result(
            f"grader process exceeded {error.timeout} seconds; attribution is unresolved",
            error_type="grader_timeout",
            stdout=error.stdout,
            stderr=error.stderr,
        )
    except OSError as error:
        return invalid_result(str(error), error_type="grader_launch_error")
    try:
        result = json.loads(next(line for line in reversed(proc.stdout.splitlines()) if line.strip()))
    except (StopIteration, json.JSONDecodeError):
        return invalid_result(
            "grader did not emit a parseable JSON result; stderr is preserved for timeout or process-failure attribution",
            error_type="invalid_grader_output",
            exit_code=proc.returncode,
            stdout=proc.stdout,
            stderr=proc.stderr,
        )
    if (
        isinstance(result, dict)
        and result.get("grader_version") == GRADER_VERSION
        and result.get("grader_status") == "invalid"
        and result.get("task_id") == task_id
        and proc.returncode == 2
    ):
        result["grader_reason"] = result.get("invalid_reason")
        result["grader_error_type"] = "grader_stage_unresolved"
        result["grader_exit_code"] = proc.returncode
        result["grader_stdout_tail"] = proc.stdout[-4000:]
        result["grader_stderr_tail"] = proc.stderr[-4000:]
        return result
    required_bool_fields = ("passed", "boundary_passed", "target_exists", "target_is_symlink")
    optional_stage_fields = (
        ("public_stage", "public_passed"),
        ("behavior_stage", "behavior_passed"),
    )
    stages_match_schema = all(
        isinstance(result.get(stage_name), dict)
        and result[stage_name].get("status")
        in {"passed", "failed", "timeout", "skipped"}
        and (
            result[stage_name].get("status") == "skipped"
            and result.get(passed_field) is None
            or result[stage_name].get("status") != "skipped"
            and type(result.get(passed_field)) is bool
        )
        for stage_name, passed_field in optional_stage_fields
    ) if isinstance(result, dict) else False
    if (
        not isinstance(result, dict)
        or result.get("grader_version") != GRADER_VERSION
        or result.get("grader_status") != "valid"
        or result.get("task_id") != task_id
        or any(type(result.get(field)) is not bool for field in required_bool_fields)
        or not stages_match_schema
        or not isinstance(result.get("unexpected_changes"), list)
        or result.get("public_exit_code") is not None and type(result.get("public_exit_code")) is not int
        or not isinstance(result.get("public_control"), dict)
        or not isinstance(result.get("behavior_control"), dict)
        or proc.returncode not in {0, 1}
        or result["passed"] != (
            result["public_passed"] is True
            and result["behavior_passed"] is True
            and result["boundary_passed"]
        )
        or proc.returncode != (0 if result["passed"] else 1)
    ):
        return invalid_result(
            "grader JSON is missing required fields or disagrees with its process exit code",
            error_type="invalid_grader_result",
            exit_code=proc.returncode,
            stdout=proc.stdout,
            stderr=proc.stderr,
        )
    result["grader_status"] = "valid"
    result["grader_exit_code"] = proc.returncode
    if proc.stderr:
        result["grader_stderr_tail"] = proc.stderr[-4000:]
    return result


def _tool_messages(messages: list[dict[str, Any]]) -> dict[str, str]:
    """仅按 nanobot 原生 tool_call_id 提取工具回灌结果。"""
    return {
        str(message["tool_call_id"]): str(message.get("content") or "")
        for message in messages
        if message.get("role") == "tool" and message.get("tool_call_id") is not None
    }


def _event_record(event: Any) -> dict[str, Any] | None:
    """记录公开 run/tool 生命周期字段；不保留 reasoning 或文本增量。"""
    if event.type not in {"run.started", "tool.started", "tool.completed", "tool.failed", "run.completed", "run.failed"}:
        return None
    record: dict[str, Any] = {"type": event.type}
    for key in ("name", "tool_call_id", "iteration", "error"):
        value = getattr(event, key, None)
        if value is not None:
            record[key] = value
    if event.arguments is not None:
        record["arguments"] = event.arguments
    if event.metadata:
        record["metadata"] = event.metadata
    return record


def _restrict_agent_tools(bot: Any) -> list[str]:
    """保留原生 file/exec 工具组，移除消息、子 Agent、CLI 与会话管理能力。"""
    registry = bot._loop.tools
    allowed = sorted(
        name for name in registry.tool_names
        if getattr(registry.get(name), "config_key", None) in {"file", "exec"}
    )
    for name in list(registry.tool_names):
        if name not in allowed:
            registry.unregister(name)
    return allowed


async def _run_nanobot_trial(
    *,
    langfuse: Any,
    config_path: Path,
    workspace: Path,
    prompt: str,
    task_id: str,
    trial_id: str,
    trial_state: dict[str, Any] | None = None,
    task_environment: TaskEnvironment | None = None,
    hooks: list[AgentHook] | None = None,
) -> dict[str, Any]:
    """通过原生 SDK 消费事件并先清理资源；hooks 仅作用于本次 trial。"""
    _clear_langfuse_provider_switch()
    from nanobot import Nanobot
    from opentelemetry import trace

    start = time.monotonic()
    event_records: list[dict[str, Any]] = []
    pending_tools: list[dict[str, Any]] = []
    tool_observations: list[dict[str, Any]] = []
    unmatched_tool_terminals: list[dict[str, Any]] = []
    stream_exception_type: str | None = None
    result: Any = None
    root_context: dict[str, str] = {}
    visible_tools: list[str] = []
    cleanup_errors: list[BaseException] = []
    interruption_reason: str | None = None
    outcome: dict[str, Any] = {}
    with langfuse.start_as_current_observation(
        name=f"nanobot:{task_id}",
        as_type="agent",
        input={"task_id": task_id, "trial_id": trial_id},
        metadata={"trial_id": trial_id, "model": MODEL_ID, "sdk": "nanobot.run_streamed"},
    ) as root_span:
        span_context = trace.get_current_span().get_span_context()
        root_context = {"trace_id": f"{span_context.trace_id:032x}", "span_id": f"{span_context.span_id:016x}"}
        bot: Any = None
        stream: Any = None

        def finish_tool_observation(
            pending: dict[str, Any],
            *,
            terminal: dict[str, Any] | None = None,
            close_reason: str | None = None,
        ) -> None:
            """以真实 SDK 事件关闭区间；缺终态时保留 unknown，不补造成功。"""
            start_event = pending["event"]
            status = terminal["type"] if terminal else "terminal_not_observed"
            metadata = terminal.get("metadata") if terminal else None
            error = terminal.get("error") if terminal else None
            interval_metadata = {
                "iteration": start_event.get("iteration"),
                "terminal_event": status,
                "duration_semantics": "SDK tool.started to SDK terminal event; tool.completed means invocation returned, not that a background process exited",
            }
            if close_reason:
                interval_metadata["close_reason"] = close_reason
            payload = {
                "tool_call_id": start_event.get("tool_call_id"),
                "name": start_event.get("name"),
                "iteration": start_event.get("iteration"),
                "status": status,
                "error": error,
                "metadata": metadata,
                "result": None,
            }
            pending["span"].update(
                output={key: value for key, value in payload.items() if key != "result"},
                metadata=interval_metadata,
                level="ERROR" if status == "tool.failed" else "WARNING" if terminal is None else "DEFAULT",
                status_message=close_reason,
            )
            pending["span"].end()
            tool_observations.append(payload)

        try:
            bot = Nanobot.from_config(config_path, workspace=workspace)
            visible_tools = task_environment.install(bot) if task_environment is not None else _restrict_agent_tools(bot)
            stream = await bot.run_streamed(
                prompt,
                session_key=f"eval:{trial_id}",
                channel="eval",
                chat_id=trial_id,
                sender_id="evaluation",
                ephemeral=True,
                hooks=hooks,
            )
            async for event in stream.stream_events():
                record = _event_record(event)
                if record is None:
                    continue
                event_records.append(record)
                if event.type == "tool.started":
                    span = langfuse.start_observation(
                        name=f"tool:{record.get('name') or 'unknown'}",
                        as_type="tool",
                        input={"tool_call_id": record.get("tool_call_id"), "arguments": record.get("arguments")},
                        metadata={
                            "iteration": record.get("iteration"),
                            "event_interval": "SDK dispatch event to SDK after_iteration terminal event",
                            "terminal_event_observed": False,
                        },
                    )
                    pending_tools.append({"event": record, "span": span})
                elif event.type in {"tool.completed", "tool.failed"}:
                    pending_index = next(
                        (
                            index for index, item in enumerate(pending_tools)
                            if item["event"].get("tool_call_id") == record.get("tool_call_id")
                            and (record.get("iteration") is None or item["event"].get("iteration") == record.get("iteration"))
                        ),
                        None,
                    )
                    if pending_index is None:
                        unmatched_tool_terminals.append(record)
                    else:
                        pending = pending_tools.pop(pending_index)
                        finish_tool_observation(pending, terminal=record)
            result = await stream.wait()
        except asyncio.CancelledError:
            interruption_reason = "run_cancelled"
            stream_exception_type = "CancelledError"
            raise
        except Exception as error:
            stream_exception_type = type(error).__name__
            interruption_reason = f"stream_exception:{stream_exception_type}"
        finally:
            if stream is not None:
                try:
                    await stream.aclose()
                except BaseException as error:
                    cleanup_errors.append(error)
            if bot is not None:
                try:
                    await bot.aclose()
                except BaseException as error:
                    cleanup_errors.append(error)
            if task_environment is not None:
                try:
                    await task_environment.aclose()
                except BaseException as error:
                    cleanup_errors.append(error)
            close_reason = interruption_reason or ("stream_ended_without_terminal" if result is not None else "run_ended_without_terminal")
            while pending_tools:
                finish_tool_observation(pending_tools.pop(0), close_reason=close_reason)
            messages = result.messages if result is not None else []
            outputs = _tool_messages(messages)
            for observation in tool_observations:
                call_id = observation.get("tool_call_id")
                if call_id is not None and str(call_id) in outputs:
                    observation["result"] = outputs[str(call_id)]
            usage = _usage_dict(result.usage) if result is not None else None
            error_text = result.error if result is not None else None
            stop_reason = result.stop_reason if result is not None else None
            final_content = result.content if result is not None else ""
            cleanup_error_details = [
                {"type": type(error).__name__, "message": str(error)[:1000]}
                for error in cleanup_errors
            ]
            outcome = {
                "task_id": task_id,
                "trial_id": trial_id,
                "event_types": [event["type"] for event in event_records],
                "tool_observations": tool_observations,
                "unmatched_tool_terminals": unmatched_tool_terminals,
                "stop_reason": stop_reason,
                "error": error_text,
                "stream_exception_type": stream_exception_type,
                "cleanup_errors": cleanup_error_details,
                "tools_used": result.tools_used if result is not None else [],
                "visible_tools": visible_tools,
                "usage": usage,
                "content_sha256": _sha256(final_content.encode("utf-8")),
                "content_length": len(final_content),
                "duration_seconds": round(time.monotonic() - start, 6),
                "root_context": root_context,
                "events": event_records,
            }
            root_span.update(
                output={key: outcome[key] for key in ("stop_reason", "error", "stream_exception_type", "cleanup_errors", "tools_used", "visible_tools", "content_sha256")},
                metadata={"trial_id": trial_id, "tool_event_count": sum(event["type"] == "tool.started" for event in event_records), "stream_exception_type": stream_exception_type},
                level="ERROR" if error_text or stream_exception_type or cleanup_errors else "DEFAULT",
                status_message="; ".join(item["message"] for item in cleanup_error_details) or None,
                **({"usage_details": {"input": usage["input_tokens"], "output": usage["output_tokens"], "total": usage["total_tokens"]}} if usage else {}),
            )
            if trial_state is not None:
                trial_state.update({
                    "root_context": root_context,
                    "events": event_records,
                    "tool_observations": tool_observations,
                    "unmatched_tool_terminals": unmatched_tool_terminals,
                    "stop_reason": stop_reason,
                    "stream_exception_type": stream_exception_type,
                    "cleanup_errors": cleanup_error_details,
                    "usage": usage,
                })
    return outcome


def _request_projection(body: dict[str, Any], path: str) -> dict[str, Any]:
    """保留请求顺序和结构摘要，不将提示词或消息正文写入证据。"""
    stable_body = json.loads(json.dumps(body, ensure_ascii=False))
    for message in stable_body.get("messages", []):
        if message.get("role") == "tool" and isinstance(message.get("content"), str):
            message["content"] = re.sub(r"(?m)^Elapsed: [0-9.]+s$", "Elapsed: <elapsed>", message["content"])
    encoded = json.dumps(stable_body, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    tools = body.get("tools") or []
    messages = body.get("messages") or []
    tool_calls = [call for message in messages for call in message.get("tool_calls", []) if isinstance(call, dict)]
    return {
        "path": path,
        "body_sha256": _sha256(encoded),
        "model": body.get("model"),
        "stream": body.get("stream"),
        "stream_options": body.get("stream_options"),
        "message_roles": [message.get("role") for message in messages],
        "tool_message_ids": [message.get("tool_call_id") for message in messages if message.get("role") == "tool"],
        "assistant_tool_calls": [{"id": call.get("id"), "name": (call.get("function") or {}).get("name")} for call in tool_calls],
        "tool_definitions": [(tool.get("function") or {}).get("name") for tool in tools],
    }


def _reminder_seam_check(body: dict[str, Any], spec: dict[str, Any]) -> dict[str, Any]:
    """只保存 scripted 接缝断言，不把完整模型消息复制进证据。"""
    messages = body.get("messages") or []
    expected_ids = spec["tool_call_ids"]
    tool_messages = [message for message in messages if message.get("role") == "tool"]
    tool_ids = [message.get("tool_call_id") for message in tool_messages]
    assistant_ids = [
        call.get("id")
        for message in messages if message.get("role") == "assistant"
        for call in message.get("tool_calls", [])
    ]
    exact_results = (
        tool_ids == expected_ids
        and assistant_ids == expected_ids
        and all(message.get("content") == spec["tool_result"] for message in tool_messages)
    )
    reminder_text = spec.get("reminder_text")
    reminders = [
        index for index, message in enumerate(messages)
        if message.get("role") == "user" and reminder_text is not None
        and message.get("content") == reminder_text
    ]
    expected_count = spec["expected_reminder_count"]
    last_tool_index = max(
        (index for index, message in enumerate(messages) if message.get("role") == "tool"),
        default=-1,
    )
    ordered_after_tools = (
        len(reminders) == 0 and expected_count == 0 and last_tool_index == len(messages) - 1
        or len(reminders) == 1 and expected_count == 1 and reminders[0] == len(messages) - 1
        and reminders[0] > last_tool_index
    )
    return {
        "assistant_tool_call_ids": assistant_ids,
        "tool_message_ids": tool_ids,
        "all_tool_results_match": exact_results,
        "reminder_count": len(reminders),
        "reminder_after_tool_results": ordered_after_tools,
        "passed": exact_results and len(reminders) == expected_count and ordered_after_tools,
    }


class _ScriptedChatHandler(BaseHTTPRequestHandler):
    """本机 OpenAI-compatible SSE fixture，只服务预设响应并丢弃鉴权头。"""

    server_version = "NanobotLocalEval/1.0"

    def log_message(self, _format: str, *_args: Any) -> None:
        """避免在控制台记录包含请求路径或 header 的 HTTP 调试行。"""

    def do_POST(self) -> None:
        """回放 tool call、文本答复或 HTTP 400，并支持离线总时长超时场景的响应延迟。"""
        length = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(length)
        try:
            body = json.loads(raw)
        except json.JSONDecodeError:
            self._json_error(400, "invalid JSON")
            return
        if self.path != "/v1/chat/completions":
            self._json_error(404, "unexpected endpoint")
            return
        index = self.server.request_index
        self.server.request_index += 1
        if index >= len(self.server.steps):
            self._json_error(500, "offline fixture script exhausted")
            return
        step = self.server.steps[index]
        projection = _request_projection(body, self.path)
        if "reminder_seam" in step:
            projection["reminder_seam_check"] = _reminder_seam_check(body, step["reminder_seam"])
        self.server.requests.append(projection)
        if step.get("delay_before_response"):
            time.sleep(float(step["delay_before_response"]))
        if step["kind"] == "http_error":
            payload = json.dumps({"error": {"message": "offline fixture injected HTTP 400", "type": "invalid_request_error", "param": None, "code": "offline_bad_request"}}).encode("utf-8")
            self.send_response(400)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(payload)
            self.close_connection = True
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Transfer-Encoding", "chunked")
        self.send_header("Connection", "close")
        self.end_headers()
        created = 1_798_000_000
        model = body.get("model") or MODEL_ID
        if step["kind"] == "tool":
            delta = {"role": "assistant", "tool_calls": [{"index": 0, "id": step["id"], "type": "function", "function": {"name": step["name"], "arguments": json.dumps(step["arguments"], ensure_ascii=False, separators=(",", ":"))}}]}
            chunks = [
                {"id": f"chatcmpl-offline-{index}", "object": "chat.completion.chunk", "created": created, "model": model, "choices": [{"index": 0, "delta": delta, "finish_reason": None}]},
                {"id": f"chatcmpl-offline-{index}", "object": "chat.completion.chunk", "created": created, "model": model, "choices": [{"index": 0, "delta": {}, "finish_reason": "tool_calls"}]},
            ]
            prompt_tokens, completion_tokens = 120, 12
        else:
            text = str(step["content"])
            chunks = [
                {"id": f"chatcmpl-offline-{index}", "object": "chat.completion.chunk", "created": created, "model": model, "choices": [{"index": 0, "delta": {"role": "assistant", "content": text}, "finish_reason": None}]},
                {"id": f"chatcmpl-offline-{index}", "object": "chat.completion.chunk", "created": created, "model": model, "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]},
            ]
            prompt_tokens, completion_tokens = 120, 10
        if not step.get("omit_usage"):
            # 支持复现 provider 漏报用量，验证 SDK 的估算与聚合来源标记。
            chunks.append({"id": f"chatcmpl-offline-{index}", "object": "chat.completion.chunk", "created": created, "model": model, "choices": [], "usage": {"prompt_tokens": prompt_tokens, "completion_tokens": completion_tokens, "total_tokens": prompt_tokens + completion_tokens}})
        frames = [b"data: " + json.dumps(chunk, ensure_ascii=False, separators=(",", ":")).encode("utf-8") + b"\n\n" for chunk in chunks]
        frames.append(b"data: [DONE]\n\n")
        try:
            for frame in frames:
                self.wfile.write(f"{len(frame):X}\r\n".encode("ascii") + frame + b"\r\n")
                self.wfile.flush()
            self.wfile.write(b"0\r\n\r\n")
            self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError):
            self.close_connection = True

    def _json_error(self, status: int, message: str) -> None:
        """给意外协议请求返回短错误，不回显请求内容。"""
        payload = json.dumps({"error": {"message": message, "type": "offline_fixture_error"}}).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(payload)
        self.close_connection = True


class _TraceSinkHandler(BaseHTTPRequestHandler):
    """捕获真实 Langfuse OTLP exporter 的 protobuf 请求，不伪装为 Langfuse 服务。"""

    server_version = "LangfuseOtlpTestSink/1.0"

    def log_message(self, _format: str, *_args: Any) -> None:
        """不打印 exporter 的 HTTP header 或本地地址。"""

    def do_POST(self) -> None:
        """解析 protobuf span envelope 并仅保存去正文后的结构投影。"""
        from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import ExportTraceServiceRequest, ExportTraceServiceResponse

        raw = self.rfile.read(int(self.headers.get("Content-Length", "0")))
        if self.headers.get("Content-Encoding", "").lower() == "gzip":
            raw = gzip.decompress(raw)
        status = 503 if self.server.fail_all else 200
        spans: list[dict[str, Any]] = []
        if self.path.endswith("/api/public/otel/v1/traces"):
            request = ExportTraceServiceRequest()
            request.ParseFromString(raw)
            for resource in request.resource_spans:
                for scope in resource.scope_spans:
                    for span in scope.spans:
                        attrs = {attribute.key: self._any_value(attribute.value) for attribute in span.attributes}
                        spans.append({
                            "name": span.name,
                            "scope": scope.scope.name,
                            "trace_id": span.trace_id.hex(),
                            "span_id": span.span_id.hex(),
                            "parent_span_id": span.parent_span_id.hex(),
                            "attribute_keys": sorted(attrs),
                            "model": attrs.get("llm.model_name") or attrs.get("gen_ai.request.model"),
                            "openinference_kind": attrs.get("openinference.span.kind"),
                            "status_code": span.status.code,
                            "events": [
                                {
                                    "name": event.name,
                                    "exception_type": next((attribute.value.string_value for attribute in event.attributes if attribute.key == "exception.type" and attribute.value.WhichOneof("value") == "string_value"), None),
                                }
                                for event in span.events
                            ],
                        })
            self.server.posts.append({"path": self.path, "status": status, "span_count": len(spans), "spans": spans, "content_type": self.headers.get("Content-Type")})
        else:
            self.server.posts.append({"path": self.path, "status": status, "span_count": 0, "spans": [], "content_type": self.headers.get("Content-Type")})
        self.send_response(status)
        self.send_header("Content-Type", "application/x-protobuf")
        self.send_header("Connection", "close")
        self.send_header("Content-Length", "0" if status != 200 else str(len(ExportTraceServiceResponse().SerializeToString())))
        self.end_headers()
        if status == 200:
            self.wfile.write(ExportTraceServiceResponse().SerializeToString())
        self.close_connection = True

    @staticmethod
    def _any_value(value: Any) -> Any:
        """只读 span 名称和模型语义字段，不解码消息或 reasoning 正文。"""
        kind = value.WhichOneof("value")
        if kind == "string_value":
            return value.string_value
        if kind == "int_value":
            return value.int_value
        if kind == "bool_value":
            return value.bool_value
        if kind == "double_value":
            return value.double_value
        return None


class _LocalServer(ThreadingHTTPServer):
    """为本轮临时 HTTP fixture 保存脚本状态。"""

    daemon_threads = True
    allow_reuse_address = True


class _ScriptedChatServer:
    """单场景独立的本机 Chat Completions 服务。"""

    def __init__(self, steps: list[dict[str, Any]]) -> None:
        self.server = _LocalServer(("127.0.0.1", 0), _ScriptedChatHandler)
        self.server.steps = steps
        self.server.request_index = 0
        self.server.requests = []
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    @property
    def base_url(self) -> str:
        """返回 OpenAI SDK 所需的本机 v1 基础地址。"""
        host, port = self.server.server_address
        return f"http://{host}:{port}/v1"

    def __enter__(self) -> _ScriptedChatServer:
        self.thread.start()
        return self

    def __exit__(self, *_args: Any) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)


class _LocalTraceSink:
    """本机测试端点，用于解析 OTLP 导出并注入一次 exporter 503。"""

    def __init__(self) -> None:
        self.server = _LocalServer(("127.0.0.1", 0), _TraceSinkHandler)
        self.server.fail_all = False
        self.server.posts = []
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    @property
    def base_url(self) -> str:
        """返回本机 sink 地址；它不提供 Langfuse UI 或 ingest API。"""
        host, port = self.server.server_address
        return f"http://{host}:{port}"

    def __enter__(self) -> _LocalTraceSink:
        self.thread.start()
        return self

    def __exit__(self, *_args: Any) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)


def _scenario_definitions() -> dict[str, dict[str, Any]]:
    """定义可重复回放的读文件、工具恢复、执行器环境和 provider 错误场景。"""
    reference = (BASELINE_ROOT / "references" / "task-001" / "src" / "totals.py").read_text(encoding="utf-8")
    return {
        "read_file": {
            "task_id": "task-001",
            "prompt": "Read src/totals.py and briefly describe what total() does.",
            "steps": [
                {"kind": "tool", "id": "call_read_normal", "name": "read_file", "arguments": {"path": "src/totals.py"}},
                {"kind": "text", "content": "total() returns the sum of all values."},
            ],
        },
        "tool_recovery": {
            "task_id": "task-001",
            "prompt": "Fix src/totals.py so total() sums the entire sequence. Run the task tests.",
            "steps": [
                {"kind": "tool", "id": "call_read_invalid", "name": "read_file", "arguments": {}},
                {"kind": "tool", "id": "call_write_repair", "name": "write_file", "arguments": {"path": "src/totals.py", "content": reference}},
                {"kind": "text", "content": "Updated total() to sum every value."},
            ],
        },
        "provider_error": {
            "task_id": "task-001",
            "prompt": "Summarize the source file.",
            "steps": [{"kind": "http_error"}],
        },
        "exec_environment": {
            "task_id": "task-001",
            "prompt": "Use exec to print Python's executable, pytest version, and pytest module path.",
            "steps": [
                {"kind": "tool", "id": "call_exec_env", "name": "exec", "arguments": {"command": "python -c \"import sys,pytest;print(sys.executable);print(pytest.__version__);print(pytest.__file__)\""}},
                {"kind": "text", "content": "The task interpreter and pytest are available."},
            ],
        },
    }


def _prepare_span_instrumentor(langfuse: Any) -> Any:
    """启用官方 OpenInference OpenAI 插桩并隐藏请求和响应正文。"""
    from openinference.instrumentation import TraceConfig
    from openinference.instrumentation.openai import OpenAIInstrumentor
    from opentelemetry import trace

    instrumentor = OpenAIInstrumentor()
    instrumentor.instrument(
        tracer_provider=trace.get_tracer_provider(),
        config=TraceConfig(hide_inputs=True, hide_outputs=True),
    )
    return instrumentor


async def _run_case(
    *,
    langfuse: Any,
    config_path: Path,
    workspace: Path,
    workspace_root: Path,
    scenario_name: str,
    scenario: dict[str, Any],
    trial_id: str,
) -> tuple[dict[str, Any], list[dict[str, Any]], dict[str, Any] | None]:
    """回放单个 SDK 运行，随后执行外部 grader 或 interpreter 断言。"""
    _copy_initial(scenario["task_id"], workspace, workspace_root)
    with _ScriptedChatServer(scenario["steps"]) as model_server:
        _make_nanobot_config(
            path=config_path,
            workspace=workspace,
            api_base=model_server.base_url,
            api_key="offline-fixture-key",
            max_tokens=MAX_COMPLETION_TOKENS_PER_REQUEST,
            eval_python=DEFAULT_RUN_ROOT / ".venv" / "Scripts" / "python.exe",
        )
        outcome = await _run_nanobot_trial(
            langfuse=langfuse,
            config_path=config_path,
            workspace=workspace,
            prompt=scenario["prompt"],
            task_id=scenario["task_id"],
            trial_id=trial_id,
        )
        requests = list(model_server.server.requests)
    grader = _grade(scenario["task_id"], workspace) if scenario_name == "tool_recovery" else None
    if scenario_name == "exec_environment":
        messages = outcome.get("tool_observations", [])
        env_tool = next((item for item in messages if item.get("tool_call_id") == "call_exec_env"), None)
        result_text = next((item.get("result") for item in messages if item.get("tool_call_id") == "call_exec_env"), "")
        lines = str(result_text).replace("\r", "").splitlines()
        expected_python = str(DEFAULT_RUN_ROOT / ".venv" / "Scripts" / "python.exe")
        executable_ok = bool(lines) and os.path.normcase(os.path.normpath(lines[0])) == os.path.normcase(os.path.normpath(expected_python))
        pytest_ok = len(lines) >= 3 and lines[1] == "9.1.1" and ".venv\\Lib\\site-packages\\pytest\\__init__.py" in lines[2]
        outcome["exec_environment_check"] = {"tool_observed": env_tool is not None, "executable_matches_eval_venv": executable_ok, "pytest_9_1_1_imported_from_eval_venv": pytest_ok, "output_lines": lines}
    return outcome, requests, grader


def _experiment_summary(langfuse: Any, recovery: dict[str, Any], bad_grade: dict[str, Any]) -> dict[str, Any]:
    """通过官方 SDK 对离线正反样例执行本地 Experiment 与 categorical evaluator。"""
    from langfuse import Evaluation

    rows = [
        {"input": {"case": "recovery_reference", "passed": bool(recovery.get("passed"))}, "expected_output": "pass", "metadata": {"evidence": "live local Nanobot tool run plus v2 public and hidden grader"}},
        {"input": {"case": "bad_hidden_pass", "passed": bool(bad_grade.get("passed"))}, "expected_output": "fail", "metadata": {"evidence": "known-defect patch rejected by v2 grader"}},
    ]

    def task(*, item: dict[str, Any], **_kwargs: Any) -> str:
        """返回预先获得的离线验收分类，不启动额外 Agent。"""
        return "pass" if item["input"]["passed"] else "fail"

    def evaluator(*, output: str, **_kwargs: Any) -> Any:
        """把外部 grader 本身的分类写入 Langfuse categorical score。"""
        value = output if output in {"pass", "fail", "not_run"} else "not_run"
        return Evaluation(name="repository_acceptance", value=value, data_type="CATEGORICAL", comment="Offline v2 grader outcome")

    result = langfuse.run_experiment(
        name="nanobot-native-offline-20261023",
        description="本机 scripted provider、Nanobot SDK 事件和外部 v2 grader 闭环。",
        data=rows,
        task=task,
        evaluators=[evaluator],
        max_concurrency=1,
        metadata={"mode": "offline", "model_requests": 0, "real_deepseek_requests": 0},
    )
    return {
        "api": "Langfuse.run_experiment",
        "run_name": result.run_name,
        "experiment_id": result.experiment_id,
        "experiment_url": result.experiment_url,
        "item_count": len(result.item_results),
        "items": [
            {
                "case": item.item["input"]["case"],
                "output": item.output,
                "evaluations": [{"name": score.name, "value": score.value, "data_type": score.data_type} for score in item.evaluations],
                "trace_id": item.trace_id,
            }
            for item in result.item_results
        ],
        "run_evaluations": [{"name": score.name, "value": score.value} for score in result.run_evaluations],
    }


def _offline(args: argparse.Namespace) -> int:
    """运行本机脚本服务、Langfuse exporter、SDK 实验和对照验收。"""
    _safe_proxy_environment()
    _clear_langfuse_provider_switch()
    from langfuse import Langfuse
    run_root: Path = args.run_root.resolve()
    run_id = _utc_id()
    evidence_root = run_root / "evidence" / f"offline-{run_id}"
    workspace_root = evidence_root / "workspaces"
    config_root = evidence_root / "configs"
    if evidence_root.exists():
        raise FileExistsError(evidence_root)
    workspace_root.mkdir(parents=True)
    config_root.mkdir(parents=True)
    from loguru import logger
    logger.remove()
    logger.add(str(evidence_root / "nanobot.log"), level="INFO", encoding="utf-8", backtrace=False, diagnose=False)
    logging.basicConfig(filename=str(evidence_root / "exporter.log"), level=logging.WARNING, encoding="utf-8")
    scenarios = _scenario_definitions()
    result: dict[str, Any] = {
        "created_at_utc": run_id,
        "mode": "offline-local-fixture",
        "real_deepseek_requests": 0,
        "official_langfuse_platform_connected": False,
        "trace_sink_kind": "ephemeral local OTLP protobuf test sink",
        "versions": {"langfuse": "5.0.4", "openai": "3.36.0", "openinference_instrumentation_openai": "0.1.65"},
        "cases": {},
    }
    with _LocalTraceSink() as sink:
        langfuse = Langfuse(
            public_key="pk-lf-offline-fixture",
            secret_key="sk-lf-offline-fixture",
            base_url=sink.base_url,
            tracing_enabled=True,
            flush_at=512,
            flush_interval=30,
            otel_compression="gzip",
        )
        instrumentor = _prepare_span_instrumentor(langfuse)
        for name, scenario in scenarios.items():
            workspace = workspace_root / name
            config_path = config_root / f"{name}.json"
            outcome, requests, grader = asyncio.run(_run_case(
                langfuse=langfuse,
                config_path=config_path,
                workspace=workspace,
                workspace_root=workspace_root,
                scenario_name=name,
                scenario=scenario,
                trial_id=f"offline-{name}",
            ))
            result["cases"][name] = {"instrumented": outcome, "instrumented_requests": requests, "grader": grader}
        langfuse.flush()
        successful_export_posts = len([post for post in sink.server.posts if post["status"] == 200 and post["path"].endswith("/api/public/otel/v1/traces")])
        instrumented_span_records = [span for post in sink.server.posts if post["status"] == 200 for span in post["spans"]]

        # 503 只影響接下來一次 trace batch；Agent 的模型 endpoint 仍返回相同固定答案。
        sink.server.fail_all = True
        failure_scenario = scenarios["read_file"]
        failure_outcome, failure_requests, _ = asyncio.run(_run_case(
            langfuse=langfuse,
            config_path=config_root / "exporter-failure.json",
            workspace=workspace_root / "read_file",
            workspace_root=workspace_root,
            scenario_name="read_file",
            scenario=failure_scenario,
            trial_id="offline-read_file",
        ))
        try:
            langfuse.flush()
        except Exception as error:
            result["exporter_failure_flush_exception_type"] = type(error).__name__
        failure_posts = [post for post in sink.server.posts if post["status"] == 503]
        sink.server.fail_all = False
        instrumentor.uninstrument()

        # 關閉 OpenInference 插樁後，以同一個 Nanobot SDK 和相同 scripted request 重跑。
        for name, scenario in scenarios.items():
            outcome, requests, grader = asyncio.run(_run_case(
                langfuse=langfuse,
                config_path=config_root / f"{name}-uninstrumented.json",
                workspace=workspace_root / name,
                workspace_root=workspace_root,
                scenario_name=name,
                scenario=scenario,
                trial_id=f"offline-{name}",
            ))
            result["cases"][name]["uninstrumented"] = outcome
            result["cases"][name]["uninstrumented_requests"] = requests
            if grader is not None:
                result["cases"][name]["uninstrumented_grader"] = grader
        langfuse.flush()

        root_spans = [span for span in instrumented_span_records if span["scope"] == "langfuse-sdk"]
        model_spans = [span for span in instrumented_span_records if span["scope"].startswith("openinference.instrumentation.openai")]
        uninstrumented_trace_ids = {
            result["cases"][name]["uninstrumented"]["root_context"]["trace_id"]
            for name in scenarios
        }
        uninstrumented_model_spans = [
            span for post in sink.server.posts if post["status"] == 200
            for span in post["spans"]
            if span["scope"].startswith("openinference.instrumentation.openai")
            and span["trace_id"] in uninstrumented_trace_ids
        ]
        result["exporter"] = {
            "endpoint_path": "/api/public/otel/v1/traces",
            "successful_export_posts": successful_export_posts,
            "instrumented_langfuse_root_span_count": len(root_spans),
            "openinference_openai_model_span_count": len(model_spans),
            "model_span_sample": model_spans[:12],
            "model_spans_without_instrumentor": len(uninstrumented_model_spans),
            "fail_open_probe": {"status": "observed_503" if failure_posts else "no_503_observed", "post_count": len(failure_posts), "agent_stop_reason": failure_outcome.get("stop_reason"), "agent_error": failure_outcome.get("error"), "request_count": len(failure_requests)},
            "sink_posts": [{"path": post["path"], "status": post["status"], "span_count": post["span_count"], "content_type": post["content_type"]} for post in sink.server.posts],
        }

        experiment_client = Langfuse(
            public_key="pk-lf-offline-experiment",
            secret_key="sk-lf-offline-experiment",
            base_url=sink.base_url,
            tracing_enabled=False,
        )
        recovery_grade = result["cases"]["tool_recovery"]["grader"] or {}
        bad_patch_path = workspace_root / "bad-hidden-pass"
        _copy_initial("task-002", bad_patch_path, workspace_root)
        (bad_patch_path / "src" / "limits.py").write_text(
            '"""闭区间数值约束。"""\n\ndef clamp(value: int, lower: int, upper: int) -> int:\n'
            '    """将 value 限制在 [lower, upper]；下界高于上界时应拒绝参数。"""\n'
            '    if lower > upper:\n        raise ValueError("lower must not exceed upper")\n'
            '    return lower\n',
            encoding="utf-8",
        )
        bad_grade = _grade("task-002", bad_patch_path)
        result["local_experiment"] = _experiment_summary(experiment_client, recovery_grade, bad_grade)
        experiment_client.shutdown()
        langfuse.shutdown()

    # 断言均针对本轮确实回放的闭环，失败时仍保留 summary 供检查。
    assertions = {
        "recovery_public_and_hidden_grade_pass": bool((result["cases"]["tool_recovery"]["grader"] or {}).get("passed")),
        "visible_tools_are_limited_to_file_and_exec": all(
            {"read_file", "write_file", "exec"} <= set(case["instrumented"]["visible_tools"])
            and not set(case["instrumented"]["visible_tools"]) & {"message", "send_session_message", "subagent", "create_goal", "update_goal", "run_cli_app", "my"}
            for case in result["cases"].values()
        ),
        "invalid_tool_args_reached_native_failed_event": any(event["type"] == "tool.failed" and event.get("tool_call_id") == "call_read_invalid" for event in result["cases"]["tool_recovery"]["instrumented"].get("events", [])),
        "interpreter_and_pytest_resolved_from_external_venv": all(result["cases"]["exec_environment"][key]["exec_environment_check"]["executable_matches_eval_venv"] and result["cases"]["exec_environment"][key]["exec_environment_check"]["pytest_9_1_1_imported_from_eval_venv"] for key in ("instrumented", "uninstrumented")),
        "instrumented_and_uninstrumented_requests_match": all(result["cases"][name]["instrumented_requests"] == result["cases"][name]["uninstrumented_requests"] for name in scenarios),
        "instrumented_and_uninstrumented_results_match": all(_comparable_result(result["cases"][name]["instrumented"]) == _comparable_result(result["cases"][name]["uninstrumented"]) for name in scenarios),
        "official_openinference_spans_exported": len(model_spans) >= len([case for case in scenarios for _ in result["cases"][case]["instrumented_requests"]]),
        "uninstrumented_runs_have_no_openinference_model_spans": len(uninstrumented_model_spans) == 0,
        "native_sdk_provider_error_captured": "offline fixture injected HTTP 400" in str(result["cases"]["provider_error"]["instrumented"].get("error")) and result["cases"]["provider_error"]["instrumented"].get("stop_reason") == "error",
        "native_provider_error_span_records_bad_request_type": any(
            event.get("exception_type", "").endswith("BadRequestError")
            for span in model_spans
            if span["trace_id"] == result["cases"]["provider_error"]["instrumented"]["root_context"]["trace_id"]
            for event in span.get("events", [])
        ),
        "exporter_failure_did_not_change_agent_result": _comparable_result(failure_outcome) == _comparable_result(result["cases"]["read_file"]["instrumented"]),
        "experiment_positive_and_negative_cases_scored": len(result["local_experiment"]["items"]) == 2 and {item["output"] for item in result["local_experiment"]["items"]} == {"pass", "fail"} and {item["evaluations"][0]["value"] for item in result["local_experiment"]["items"]} == {"pass", "fail"},
    }
    result["assertions"] = assertions
    result["offline_evaluation_counts"] = {"N_plan": 0, "N_attempt": 0, "N_valid": 0, "N_pass": 0, "meaning": "scripted mechanism cases are not real-model evaluation trials"}
    result_path = evidence_root / "offline-summary.json"
    _write_json(result_path, result)
    (evidence_root / "offline.log").write_text(
        "\n".join([f"{key}: {'PASS' if value else 'FAIL'}" for key, value in assertions.items()]) + f"\nsummary: {result_path}\n",
        encoding="utf-8",
    )
    print(json.dumps({"summary": str(result_path), "assertions": assertions, "exporter": result["exporter"], "local_experiment": result["local_experiment"]}, ensure_ascii=False, indent=2, default=str))
    return 0 if all(assertions.values()) else 1


def _comparable_result(result: dict[str, Any]) -> dict[str, Any]:
    """提取对照条件间稳定的结果字段，不比较纳秒级运行时长和 trace id。"""
    usage = result.get("usage")
    if usage is not None:
        usage = {key: value for key, value in usage.items() if key not in {"generation_ms", "ttft_ms", "timed_requests"}}
    events = [
        {key: event.get(key) for key in ("type", "name", "tool_call_id", "iteration", "arguments", "error") if key in event}
        for event in result.get("events", [])
    ]
    environment = result.get("exec_environment_check")
    if environment is not None:
        environment = {key: environment.get(key) for key in ("tool_observed", "executable_matches_eval_venv", "pytest_9_1_1_imported_from_eval_venv")}
    return {
        "stop_reason": result.get("stop_reason"),
        "error": result.get("error"),
        "stream_exception_type": result.get("stream_exception_type"),
        "tools_used": result.get("tools_used"),
        "visible_tools": result.get("visible_tools"),
        "usage": usage,
        "content_sha256": result.get("content_sha256"),
        "events": events,
        "exec_environment_check": environment,
    }


def _positive_int(value: str) -> int:
    """解析必须为正的 trial、token 或秒数预算。"""
    try:
        result = int(value)
    except ValueError as error:
        raise argparse.ArgumentTypeError("must be an integer") from error
    if result <= 0:
        raise argparse.ArgumentTypeError("must be greater than zero")
    return result


def _positive_float(value: str) -> float:
    """解析必须为有限正数的美元预算。"""
    try:
        result = float(value)
    except ValueError as error:
        raise argparse.ArgumentTypeError("must be a number") from error
    if result <= 0 or not (result < float("inf")):
        raise argparse.ArgumentTypeError("must be finite and greater than zero")
    return result


def _read_required_real_secrets(service_env_path: Path) -> tuple[str, str, str]:
    """仅在真实批次显式启动后加载 DeepSeek 和生成的本地 Langfuse key。"""
    from dotenv import dotenv_values

    source = dotenv_values(REPO_ROOT / ".env")
    deepseek_key = source.get("DEEPSEEK_API_KEY")
    if not deepseek_key:
        raise RuntimeError("DEEPSEEK_API_KEY is absent from the project .env file")
    local = dotenv_values(service_env_path)
    public_key = local.get("LANGFUSE_INIT_PROJECT_PUBLIC_KEY")
    secret_key = local.get("LANGFUSE_INIT_PROJECT_SECRET_KEY")
    if not public_key or not secret_key:
        raise RuntimeError("local Langfuse project keys are absent from the generated service env file")
    return str(deepseek_key), str(public_key), str(secret_key)


def _require_local_langfuse(port: int = 3000) -> None:
    """在读取凭据前确认本机 Langfuse web 端口可连。"""
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=2):
            return
    except OSError as error:
        raise RuntimeError(f"local Langfuse is not reachable at 127.0.0.1:{port}") from error


def _real_budget_configuration(
    args: argparse.Namespace,
    *,
    planned: int,
    max_tool_iterations: int | None = None,
) -> dict[str, Any]:
    """纯计算预算门槛和每请求输出cap，供plan与运行配置共用。"""
    token_limit = getattr(args, "max_total_tokens", None)
    cost_limit = getattr(args, "max_total_cost_usd", None)
    time_limit = getattr(args, "max_total_seconds", None)
    allocation_ceiling = None
    if token_limit is not None and cost_limit is not None:
        # 缺省cap继续按最贵输出费率预分配；它只控制单请求cap，不控制总量停止。
        allocation_ceiling = min(
            token_limit,
            int(cost_limit * 1_000_000 / OUTPUT_PEAK_USD_PER_MILLION),
        )
    explicit_cap = getattr(args, "max_output_tokens_per_request", None)
    if explicit_cap is not None:
        output_cap = explicit_cap
    elif allocation_ceiling is not None:
        iteration_limit = MAX_TOOL_ITERATIONS if max_tool_iterations is None else max_tool_iterations
        output_cap = min(
            MAX_COMPLETION_TOKENS_PER_REQUEST,
            max(1, allocation_ceiling // max(1, planned * (iteration_limit + 1))),
        )
    else:
        output_cap = None
    return {
        "max_total_tokens": token_limit,
        "max_total_cost_usd": cost_limit,
        "max_total_seconds": time_limit,
        "token_stop_limit": token_limit,
        "cost_stop_limit_usd": cost_limit,
        "agent_time_stop_limit_seconds": time_limit,
        # 保留旧字段名，但现在表示真实的总token停止值，不是cap分配折算值。
        "effective_token_ceiling": token_limit,
        "cap_allocation_token_ceiling": allocation_ceiling,
        "per_request_output_cap": output_cap,
        "stop_semantics": "independent_token_cost_time",
    }


class _RealBudget:
    """累计报告与估算用量，分别按token、费用及时限停止后续真实请求。"""

    def __init__(self, *, args: argparse.Namespace, planned: int) -> None:
        self.configuration = _real_budget_configuration(args, planned=planned)
        self.tokens_limit = args.max_total_tokens
        self.cost_limit = args.max_total_cost_usd
        self.deadline = time.monotonic() + args.max_total_seconds
        self.effective_tokens_limit = self.configuration["effective_token_ceiling"]
        self.cap_allocation_token_ceiling = self.configuration["cap_allocation_token_ceiling"]
        self.request_output_cap = self.configuration["per_request_output_cap"]
        self.used_tokens = 0
        self.reported_tokens = 0
        self.estimated_tokens = 0
        self.unknown_usage_trials = 0
        self.usage_source_counts = {"reported": 0, "estimated": 0, "mixed": 0, "unknown": 0}
        self.estimated_cost = 0.0
        self.cost_estimate_source = "input_output_tokens_at_peak_prices; estimate, not provider billing"
        self.stop_reason: str | None = None

    def available(self) -> bool:
        """检查开始下一 trial 前剩余时间、token、费用与用量可知性。"""
        if self.stop_reason:
            return False
        if time.monotonic() >= self.deadline:
            self.stop_reason = "time_budget_exhausted"
        elif self.used_tokens >= self.tokens_limit or self.estimated_cost >= self.cost_limit:
            self.stop_reason = "token_or_cost_budget_exhausted"
        return self.stop_reason is None

    def record(self, usage: dict[str, Any] | None) -> None:
        """保存精确来源拆分；非报告或未知用量后不再启动下一 trial。"""
        if usage is None:
            self.unknown_usage_trials += 1
            self.usage_source_counts["unknown"] += 1
            self.stop_reason = "usage_unknown_after_trial"
            return
        source = usage.get("source")
        input_tokens = int(usage["input_tokens"])
        output_tokens = int(usage["output_tokens"])
        total_tokens = int(usage["total_tokens"])
        reported_tokens = int(usage["reported_tokens"])
        estimated_tokens = int(usage["estimated_tokens"])
        self.used_tokens += total_tokens
        self.reported_tokens += reported_tokens
        self.estimated_tokens += estimated_tokens
        self.estimated_cost += (input_tokens * INPUT_PEAK_USD_PER_MILLION + output_tokens * OUTPUT_PEAK_USD_PER_MILLION) / 1_000_000
        if source not in {"reported", "estimated", "mixed"}:
            self.unknown_usage_trials += 1
            self.usage_source_counts["unknown"] += 1
            self.stop_reason = "usage_source_unknown_after_trial"
            return
        self.usage_source_counts[source] += 1
        if source != "reported":
            self.stop_reason = f"usage_{source}_after_trial"
        elif self.used_tokens >= self.tokens_limit or self.estimated_cost >= self.cost_limit:
            self.stop_reason = "budget_reached_after_trial"


async def _real_task_runner(
    *,
    args: argparse.Namespace,
    langfuse: Any,
    config_path: Path,
    run_root: Path,
    budget: _RealBudget,
    counters: dict[str, int],
) -> dict[str, Any]:
    """执行一个隔离 trial，区分 Agent 失败与无效验收并立即保存结果。"""
    _clear_langfuse_provider_switch()

    item = args._current_experiment_item
    task_id = str(item["metadata"]["task_id"])
    trial_id = str(item["metadata"]["trial_id"])
    experiment_context = getattr(args, "_experiment_context", {})
    counters.setdefault("N_invalid", 0)
    if not budget.available():
        output = {
            "trial_id": trial_id,
            "task_id": task_id,
            "experiment_id": experiment_context.get("experiment_id"),
            "experiment_run_name": experiment_context.get("run_name"),
            "run_outcome": "not_started",
            "trial_validity": "not_run",
            "validity_reason": budget.stop_reason,
            "grade_outcome": "not_run",
            "usage": None,
            "usage_status": "unknown",
            "usage_source": "unknown",
            "usage_origin": "Nanobot RunResult.usage",
            "reported_tokens": 0,
            "estimated_tokens": 0,
            "budget_stop_reason": budget.stop_reason,
        }
        _persist_trial_result(run_root, output)
        return output
    counters["N_attempt"] += 1
    workspace_root = run_root / "workspaces"
    workspace = workspace_root / trial_id
    _copy_initial(task_id, workspace, workspace_root)
    _make_nanobot_config(
        path=config_path,
        workspace=workspace,
        api_base=REAL_API_BASE,
        api_key="${DEEPSEEK_API_KEY}",
        max_tokens=budget.request_output_cap,
        eval_python=DEFAULT_RUN_ROOT / ".venv" / "Scripts" / "python.exe",
    )
    remaining = max(0.01, budget.deadline - time.monotonic())
    start = time.monotonic()
    trial_state: dict[str, Any] = {}
    timeout_scope = asyncio.timeout(remaining)
    try:
        async with timeout_scope:
            outcome = await _run_nanobot_trial(
                langfuse=langfuse,
                config_path=config_path,
                workspace=workspace,
                prompt=str(item["input"]["prompt"]),
                task_id=task_id,
                trial_id=trial_id,
                trial_state=trial_state,
            )
    except TimeoutError:
        if not timeout_scope.expired():
            raise
        budget.stop_reason = "time_budget_exhausted"
        cleanup_errors = trial_state.get("cleanup_errors", [])
        timeout_usage = trial_state.get("usage")
        budget.record(timeout_usage)
        budget.stop_reason = "time_budget_exhausted"
        if cleanup_errors:
            counters["N_invalid"] += 1
            trial_validity = "harness_invalid"
            validity_reason = "agent_resource_cleanup_failed"
            grade_outcome = "invalid"
        else:
            # 已启动的预算失败保留在有效分母，评分未运行时不伪造 fail score。
            counters["N_valid"] += 1
            trial_validity = "valid"
            validity_reason = "time_budget_exhausted_after_cleanup"
            grade_outcome = "not_run"
        output = {
            "trial_id": trial_id,
            "task_id": task_id,
            "experiment_id": experiment_context.get("experiment_id"),
            "experiment_run_name": experiment_context.get("run_name"),
            "run_outcome": "budget_exceeded",
            "trial_validity": trial_validity,
            "validity_reason": validity_reason,
            "grade_outcome": grade_outcome,
            "grader": {"grader_status": "invalid", "grader_error_type": "agent_resource_cleanup_failed"} if cleanup_errors else None,
            "usage": timeout_usage,
            "usage_status": _usage_source(timeout_usage),
            "usage_source": _usage_source(timeout_usage),
            "usage_origin": "Nanobot RunResult.usage",
            "reported_tokens": int((timeout_usage or {}).get("reported_tokens", 0)),
            "estimated_tokens": int((timeout_usage or {}).get("estimated_tokens", 0)),
            "duration_seconds": round(time.monotonic() - start, 6),
            "tool_event_count": sum(event["type"] == "tool.started" for event in trial_state.get("events", [])),
            "tool_observations": trial_state.get("tool_observations", []),
            "stream_exception_type": trial_state.get("stream_exception_type"),
            "cleanup_errors": cleanup_errors,
            "trace_id": trial_state.get("root_context", {}).get("trace_id"),
            "agent_span_id": trial_state.get("root_context", {}).get("span_id"),
            "budget_stop_reason": budget.stop_reason,
        }
        _persist_trial_result(run_root, output)
        return output
    usage = outcome.get("usage")
    budget.record(usage)
    cleanup_errors = outcome.get("cleanup_errors", [])
    if cleanup_errors:
        grader = {"grader_status": "invalid", "grader_error_type": "agent_resource_cleanup_failed", "cleanup_errors": cleanup_errors}
    else:
        try:
            grader = _grade(
                task_id,
                workspace,
                public_timeout_seconds=getattr(args, "_grader_public_timeout_seconds", 120.0),
                hidden_timeout_seconds=getattr(args, "_grader_hidden_timeout_seconds", 10.0),
            )
        except Exception as error:
            grader = {
                "grader_status": "invalid",
                "passed": None,
                "grader_error_type": "grader_adapter_error",
                "grader_reason": str(error)[:2000],
                "grader_exit_code": None,
            }
    grader_valid = grader.get("grader_status") == "valid"
    if grader_valid:
        counters["N_valid"] += 1
    else:
        counters["N_invalid"] += 1
    if grader_valid and grader.get("passed") is True:
        counters["N_pass"] += 1
    if outcome.get("error"):
        run_outcome = "provider_error" if "api" in str(outcome["error"]).lower() or "http" in str(outcome["error"]).lower() else "runtime_error"
    else:
        run_outcome = outcome.get("stop_reason") or "runtime_error"
    output = {
        "trial_id": trial_id,
        "task_id": task_id,
        "experiment_id": experiment_context.get("experiment_id"),
        "experiment_run_name": experiment_context.get("run_name"),
        "run_outcome": run_outcome,
        "trial_validity": "valid" if grader_valid else "harness_invalid",
        "validity_reason": None if grader_valid else grader.get("grader_error_type"),
        "grade_outcome": ("pass" if grader.get("passed") is True else "fail") if grader_valid else "invalid",
        "boundary_passed": grader.get("boundary_passed"),
        "usage": usage,
        "usage_status": _usage_source(usage),
        "usage_source": _usage_source(usage),
        "usage_origin": "Nanobot RunResult.usage",
        "reported_tokens": int((usage or {}).get("reported_tokens", 0)),
        "estimated_tokens": int((usage or {}).get("estimated_tokens", 0)),
        "duration_seconds": round(time.monotonic() - start, 6),
        "tool_event_count": sum(event["type"] == "tool.started" for event in outcome.get("events", [])),
        "tool_observations": outcome.get("tool_observations", []),
        "unmatched_tool_terminals": outcome.get("unmatched_tool_terminals", []),
        "stream_exception_type": outcome.get("stream_exception_type"),
        "agent_error": outcome.get("error"),
        "cleanup_errors": cleanup_errors,
        "content_sha256": outcome.get("content_sha256"),
        "trace_id": outcome.get("root_context", {}).get("trace_id"),
        "agent_span_id": outcome.get("root_context", {}).get("span_id"),
        "grader": grader,
        "budget_stop_reason": budget.stop_reason,
    }
    _persist_trial_result(run_root, output)
    return output


def _real(args: argparse.Namespace) -> int:
    """预算校验后要求本机 Langfuse 可用，再读取真实模型与项目凭据。"""
    planned = len(TASK_IDS) * args.n_per_task
    if any(value <= 0 for value in (args.n_per_task, args.max_total_tokens, args.max_total_seconds)) or args.max_total_cost_usd <= 0:
        raise ValueError("all requested budgets must be positive")
    if planned < 1:
        raise ValueError("planned trial count must be positive")
    _safe_proxy_environment()
    _require_local_langfuse()
    secret_values = _read_required_real_secrets(args.run_root / "service" / ".env")
    deepseek_key, public_key, secret_key = secret_values
    os.environ["DEEPSEEK_API_KEY"] = deepseek_key
    _clear_langfuse_provider_switch()
    from langfuse import Evaluation, Langfuse
    from openinference.instrumentation import TraceConfig
    from openinference.instrumentation.openai import OpenAIInstrumentor
    from opentelemetry import trace

    run_root: Path = args.run_root.resolve()
    run_id = _utc_id()
    evidence_root = run_root / "evidence" / f"real-{run_id}"
    if evidence_root.exists():
        raise FileExistsError(evidence_root)
    evidence_root.mkdir(parents=True)
    config_path = evidence_root / "config" / "nanobot-config.json"
    budget = _RealBudget(args=args, planned=planned)
    counters = {"N_plan": planned, "N_attempt": 0, "N_valid": 0, "N_pass": 0, "N_invalid": 0}
    experiment_id = _sha256(run_id.encode("utf-8"))[:16]
    run_name = f"real-{run_id}"
    args._experiment_context = {"experiment_id": experiment_id, "run_name": run_name}
    data = []
    for task_id in TASK_IDS:
        prompt = (BASELINE_ROOT / "prompts" / f"{task_id}.md").read_text(encoding="utf-8")
        for repeat in range(1, args.n_per_task + 1):
            trial_id = f"{task_id}-{repeat:03d}"
            data.append({"input": {"task_id": task_id, "prompt": prompt}, "expected_output": None, "metadata": {"task_id": task_id, "trial_id": trial_id}})
    langfuse = Langfuse(public_key=public_key, secret_key=secret_key, base_url="http://127.0.0.1:3000", tracing_enabled=True, flush_at=512, flush_interval=10)
    instrumentor = OpenAIInstrumentor()
    instrumentor.instrument(tracer_provider=trace.get_tracer_provider(), config=TraceConfig(hide_inputs=True, hide_outputs=True))
    args._experiment_data = data

    async def task(*, item: dict[str, Any], **_kwargs: Any) -> dict[str, Any]:
        """逐项执行试验，Langfuse SDK 的 max_concurrency=1 保持严格串行。"""
        args._current_experiment_item = item
        return await _real_task_runner(args=args, langfuse=langfuse, config_path=config_path, run_root=evidence_root, budget=budget, counters=counters)

    def evaluator(*, output: dict[str, Any], **_kwargs: Any) -> list[Any]:
        """只为有效且已得到 pass/fail 结论的 grader 结果创建分数。"""
        if output.get("trial_validity") != "valid" or output.get("grade_outcome") not in {"pass", "fail"}:
            return []
        if output["grade_outcome"] == "pass" and output.get("boundary_passed") is not True:
            return []
        return [Evaluation(
            name="repository_acceptance",
            value=output["grade_outcome"],
            data_type="CATEGORICAL",
            comment="External v4 grader produced a valid result",
            metadata={"trial_validity": output["trial_validity"], "run_outcome": output.get("run_outcome")},
        )]

    experiment = langfuse.run_experiment(
        name="nanobot-deepseek-flash-native",
        run_name=run_name,
        experiment_id=experiment_id,
        description=f"Nanobot native SDK; direct Chat Completions; peak-price ceiling from {PRICING_DATE}.",
        data=data,
        task=task,
        evaluators=[evaluator],
        max_concurrency=1,
        metadata={"model": MODEL_ID, "provider": "deepseek", "api_base": REAL_API_BASE, "n_per_task": args.n_per_task, "max_total_tokens": args.max_total_tokens, "max_total_cost_usd": args.max_total_cost_usd, "max_total_seconds": args.max_total_seconds, "pricing_date": PRICING_DATE, "pricing_source": PRICING_SOURCE},
    )
    instrumentor.uninstrument()
    langfuse.flush()
    langfuse.shutdown()
    experiment_items = [
        {
            "trial_id": (item.output or {}).get("trial_id"),
            "experiment_id": item.experiment_id,
            "experiment_item_trace_id": item.trace_id,
            "agent_trace_id": (item.output or {}).get("trace_id"),
            "trial_validity": (item.output or {}).get("trial_validity"),
            "grade_outcome": (item.output or {}).get("grade_outcome"),
            "evaluations": [{"name": score.name, "value": score.value, "data_type": score.data_type} for score in item.evaluations],
        }
        for item in experiment.item_results
    ]
    _write_json(evidence_root / "experiment-items.json", experiment_items)
    summary = {
        "created_at_utc": run_id,
        "model": MODEL_ID,
        "provider": "deepseek",
        "api_base": REAL_API_BASE,
        "counts": counters,
        "budgets": {**budget.configuration, "pricing_date": PRICING_DATE, "pricing_source": PRICING_SOURCE, "cost_estimate_basis": budget.cost_estimate_source, "estimated_cost_usd": round(budget.estimated_cost, 9), "usage_total_tokens": budget.used_tokens, "reported_tokens": budget.reported_tokens, "estimated_tokens": budget.estimated_tokens, "unknown_usage_trials": budget.unknown_usage_trials, "usage_source_counts": budget.usage_source_counts, "all_observed_usage_reported": budget.unknown_usage_trials == 0 and budget.estimated_tokens == 0, "stop_reason": budget.stop_reason},
        "experiment": {"run_name": experiment.run_name, "experiment_id": experiment.experiment_id, "experiment_url": experiment.experiment_url, "item_count": len(experiment.item_results), "items_path": str(evidence_root / "experiment-items.json")},
    }
    _write_json(evidence_root / "real-summary.json", summary)
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


def _parser() -> argparse.ArgumentParser:
    """建立唯一公开命令行入口，并使 real 的四个预算参数均为必需项。"""
    parser = argparse.ArgumentParser(description="Nanobot 原生 Langfuse 离线和预算约束评测入口")
    subparsers = parser.add_subparsers(dest="mode", required=True)
    offline = subparsers.add_parser("offline", help="只连接本机 scripted model 与 OTLP test sink")
    offline.add_argument("--run-root", type=Path, default=DEFAULT_RUN_ROOT)
    offline.set_defaults(handler=_offline)
    real = subparsers.add_parser("real", help="真实 DeepSeek 批次；四个预算必须显式给出")
    real.add_argument("--run-root", type=Path, default=DEFAULT_RUN_ROOT)
    real.add_argument("--n-per-task", type=_positive_int, required=True)
    real.add_argument("--max-total-cost-usd", type=_positive_float, required=True)
    real.add_argument("--max-total-tokens", type=_positive_int, required=True)
    real.add_argument("--max-total-seconds", type=_positive_int, required=True)
    real.set_defaults(handler=_real)
    return parser


def main() -> int:
    """解析 mode 并执行本地离线或显式预算真实批次。"""
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    args = _parser().parse_args()
    return args.handler(args)


if __name__ == "__main__":
    raise SystemExit(main())
