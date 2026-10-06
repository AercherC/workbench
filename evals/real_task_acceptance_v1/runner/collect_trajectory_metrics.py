"""把真实 Agent 事件流确定性地收敛为 Real-Task Acceptance 过程指标。"""

from __future__ import annotations

import argparse
import difflib
import json
import os
import re
import shlex
import sys
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

try:  # 兼容 package import 与直接脚本调用。
    from .common import capture_snapshot, load_case, write_json
except ImportError:  # pragma: no cover - 仅直接脚本入口使用
    _SUITE_ROOT = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(_SUITE_ROOT))
    from common import capture_snapshot, load_case, write_json

try:  # 复用 Runtime 唯一动作语义表，避免 Eval 再维护一套 mutation 分类。
    from kama_claude.core.actions.model import ActionKind
    from kama_claude.core.actions.semantics import profile_action
except ModuleNotFoundError:  # pragma: no cover - 未安装 editable package 时的脚本兜底
    _REPO_ROOT = Path(__file__).resolve().parents[3]
    sys.path.insert(0, str(_REPO_ROOT / "src"))
    from kama_claude.core.actions.model import ActionKind
    from kama_claude.core.actions.semantics import profile_action

try:  # Phase 6G Recovery 字段只属于 Eval 层，不改变 Runtime 事件协议。
    from .recovery_metrics import derive_recovery_metrics
except ImportError:  # pragma: no cover - 直接脚本入口的导入兜底
    from recovery_metrics import derive_recovery_metrics


_CANONICAL_TEST_TAIL = (
    "-m",
    "unittest",
    "discover",
    "-s",
    "tests",
    "-p",
    "test_public.py",
)
_PYTHON_EXECUTABLE = re.compile(r"python(?:\d+(?:\.\d+)*)?(?:\.exe)?$", re.IGNORECASE)
_SHELL_SEGMENT_OPERATORS = frozenset({"&&", "||", ";", "|", "&"})
_SHELL_REDIRECTION_OPERATORS = frozenset({">", ">>", "<", "<<", "<<<", "&>", "&>>", ">&", "<&"})
_RETURN_CODE_KEYS = ("returncode", "return_code", "exit_code")


@dataclass(frozen=True)
class _PendingCall:
    """保留一次 started 调用的结构化参数与当时的 mutation generation。"""

    tool_name: str
    params: dict[str, Any]
    generation: int
    canonical_test: bool
    step: int = 0


# 读取 JSONL 事件；坏行跳过以保留可用的真实轨迹事实。
def load_events(path: Path) -> list[dict[str, Any]]:
    """读取事件文件并只返回顶层 object，绝不从文本输出猜测指标。"""

    events: list[dict[str, Any]] = []
    with path.open(encoding="utf-8") as stream:
        for line in stream:
            stripped = line.strip()
            if not stripped:
                continue
            try:
                value = json.loads(stripped)
            except json.JSONDecodeError:
                continue
            if isinstance(value, dict):
                events.append(value)
    return events


# 判断一个 token 是否为可接受的 Python executable spelling。
def _is_python_executable(token: str) -> bool:
    """允许 python、python3 和任意绝对 Python 路径，拒绝其它命令。"""

    basename = re.split(r"[/\\]", token)[-1]
    return _PYTHON_EXECUTABLE.fullmatch(basename) is not None


# 将 shell 文本按已知命令连接符切成可检查的轻量 command segment。
def _shell_segments(command: str) -> list[list[str]]:
    """复用 shlex 处理引号和注释，只切分本指标需要的 shell 连接符。"""

    lexer = shlex.shlex(command, posix=True, punctuation_chars="|&;<>")
    lexer.whitespace_split = True
    lexer.commenters = "#"
    segments: list[list[str]] = []
    current: list[str] = []
    for token in lexer:
        if token in _SHELL_SEGMENT_OPERATORS:
            if current:
                segments.append(current)
                current = []
            continue
        current.append(token)
    if current:
        segments.append(current)
    return segments


# 判断 canonical invocation 后是否只剩合法的 shell 重定向 token。
def _is_redirection_suffix(tokens: list[str]) -> bool:
    """允许 stderr/stdout 重定向，不把额外命令参数误认作 canonical command。"""

    index = 0
    while index < len(tokens):
        token = tokens[index]
        if token.isdigit() and index + 1 < len(tokens):
            operator = tokens[index + 1]
            if operator not in _SHELL_REDIRECTION_OPERATORS:
                return False
            if index + 2 >= len(tokens):
                return False
            target = tokens[index + 2]
            if operator in {">&", "<&"} and not (target.isdigit() or target == "-"):
                return False
            index += 3
            continue
        if token in _SHELL_REDIRECTION_OPERATORS:
            if index + 1 >= len(tokens):
                return False
            index += 2
            continue
        return False
    return True


# 判断单个 shell segment 是否是 benchmark 定义的 canonical unittest invocation。
def _is_canonical_test_segment(tokens: list[str]) -> bool:
    """只接受 Python executable 加完整 canonical argv，后缀仅可为重定向。"""

    # 允许 Agent 在 canonical command 前设置 POSIX 环境变量；不放宽额外参数语义。
    start = 0
    while start < len(tokens) and "=" in tokens[start] and not tokens[start].startswith("="):
        start += 1
    if start < len(tokens) and tokens[start] == "env":
        start += 1
        while start < len(tokens) and "=" in tokens[start] and not tokens[start].startswith("="):
            start += 1
    prefix_length = start + len(_CANONICAL_TEST_TAIL) + 1
    suffix = tokens[prefix_length:]
    # unittest 的 -v 只改变展示详细度，不改变 canonical test 覆盖范围。
    if suffix and suffix[0] == "-v":
        suffix = suffix[1:]
    return (
        len(tokens) >= prefix_length
        and _is_python_executable(tokens[start])
        and tuple(tokens[start + 1 : prefix_length]) == _CANONICAL_TEST_TAIL
        and _is_redirection_suffix(suffix)
    )


# 在真实 bash command 中识别 canonical public test，而不是匹配输出文本。
def is_canonical_test_command(tool_name: str, params: Mapping[str, Any]) -> bool:
    """识别允许轻量 shell wrapper 的 canonical unittest discover 命令。"""

    if tool_name != "bash":
        return False
    command = params.get("command")
    if not isinstance(command, str):
        return False
    try:
        segments = _shell_segments(command)
    except ValueError:
        return False
    return any(_is_canonical_test_segment(segment) for segment in segments)


# 从结构化事件字段读取 exit code；不读取 output、error_message 或其它自然语言。
def _structured_returncode(event: Mapping[str, Any]) -> int | None:
    """返回可靠的整数退出码；当前 Runtime 未提供时返回 None。"""

    def read_mapping(value: Mapping[str, Any]) -> int | None:
        for key in _RETURN_CODE_KEYS:
            code = value.get(key)
            if type(code) is int:
                return code
        return None

    direct = read_mapping(event)
    if direct is not None:
        return direct
    for container_name in ("result", "metadata", "meta"):
        container = event.get(container_name)
        if isinstance(container, Mapping):
            nested = read_mapping(container)
            if nested is not None:
                return nested
    return None


# 将结构化文件路径归一化为 path-level identity，供 read-after-write 对账。
def _path_identity(raw_path: object, workspace: Path | None) -> str | None:
    """统一斜杠、相对根和 Windows 大小写，不做 region-level 内容推断。"""

    if not isinstance(raw_path, str) or not raw_path.strip():
        return None
    value = raw_path.strip().replace("\\", "/")
    if workspace is not None:
        candidate = Path(value)
        if not candidate.is_absolute():
            value = (workspace / candidate).as_posix()
    value = os.path.normpath(value).replace("\\", "/")
    if value.startswith("./"):
        value = value[2:]
    return value.casefold() if os.name == "nt" else value


# 从结构化参数提取单个工具涉及的文件路径。
def _event_path(params: Mapping[str, Any], workspace: Path | None) -> str | None:
    """只消费 path 参数，缺失时保守返回 None。"""

    return _path_identity(params.get("path"), workspace)


# 将 command result 映射为 pass/fail/unknown observation。
def _test_observation(
    returncode: int | None,
    generation: int,
    step: int | None = None,
) -> dict[str, Any]:
    """退出码缺失时保留 unknown，避免把 Runtime tool failure 冒充业务 test failure。"""

    if returncode is None:
        status = "unknown"
    elif returncode == 0:
        status = "pass"
    else:
        status = "fail"
    result: dict[str, Any] = {
        "status": status,
        "returncode": returncode,
        "mutation_generation": generation,
    }
    if step is not None:
        result["step"] = step
    return result


@dataclass(frozen=True)
class _EfficiencyPendingCall:
    """保存效率指标需要的调用上下文，不参与 Runtime 决策。"""

    tool_name: str
    params: dict[str, Any]
    step: int
    mutation_generation: int
    failure_revision: int
    signature: str
    command_key: str | None
    path: str | None
    canonical_test: bool


def _normalized_call_signature(
    tool_name: str,
    params: Mapping[str, Any],
    workspace: Path | None,
) -> tuple[str, str | None]:
    """返回稳定调用签名与 bash 命令键，供重复调用机械对账。"""

    if tool_name == "bash":
        command = params.get("command")
        text = command.strip() if isinstance(command, str) else ""
        cwd = params.get("cwd")
        cwd_text = str(cwd) if cwd is not None else str(workspace or "")
        key = json.dumps(
            {"command": text, "cwd": cwd_text},
            ensure_ascii=False,
            sort_keys=True,
        )
        return f"bash:{key}", key
    return (
        f"{tool_name}:{json.dumps(dict(params), ensure_ascii=False, sort_keys=True, default=str)}",
        None,
    )


def _result_text(event: Mapping[str, Any], *, failed: bool) -> str | None:
    """只读取结构化工具事件中的结果字段，不从模型文本推断测试状态。"""

    value = event.get("error_message" if failed else "output")
    return value if isinstance(value, str) else None


def _missing_path_failure(
    tool_name: str,
    params: Mapping[str, Any],
    error_message: str | None,
) -> bool:
    """识别有明确缺失路径证据的失败，避免把所有 runtime_error 算成猜路径。"""

    message = (error_message or "").lower()
    missing_markers = (
        "not found",
        "no such file",
        "does not exist",
        "cannot find",
        "cannot cd",
        "directory not found",
    )
    if not any(marker in message for marker in missing_markers):
        return False
    if tool_name == "read_file":
        return isinstance(params.get("path"), str) and bool(str(params["path"]).strip())
    if tool_name == "bash":
        command = params.get("command")
        return isinstance(command, str) and bool(re.search(r"(?:^|\s)cd(?:\s|$)", command))
    return False


def _similar_text(left: str | None, right: str | None) -> bool:
    """以高相似度而非严格字符串相等识别重复 read 结果。"""

    if left is None or right is None:
        return False
    if left == right:
        return True
    return difflib.SequenceMatcher(None, left, right, autojunk=False).ratio() >= 0.98


def _snapshot_texts(
    snapshot: Mapping[str, Any] | None,
    workspace: Path | None,
) -> dict[str, str]:
    """把 prepare_case 快照中的相对路径归一化为 collector 使用的路径键。"""

    raw = snapshot.get("texts") if isinstance(snapshot, Mapping) else None
    if not isinstance(raw, Mapping):
        return {}
    result: dict[str, str] = {}
    for path, text in raw.items():
        identity = _path_identity(path, workspace)
        if identity is not None and isinstance(text, str):
            result[identity] = text
    return result


def _apply_replayed_mutation(
    state: dict[str, str],
    tool_name: str,
    params: Mapping[str, Any],
    workspace: Path | None,
) -> bool:
    """回放结构化 write/edit，支持按 generation 判断最终 diff 首次形成时点。"""

    path = _path_identity(params.get("path"), workspace)
    if path is None:
        return False
    if tool_name == "write_file":
        content = params.get("content")
        if not isinstance(content, str):
            return False
        state[path] = content
        return True
    if tool_name != "edit":
        return False
    old = params.get("old_string")
    new = params.get("new_string")
    current = state.get(path)
    if not isinstance(old, str) or not isinstance(new, str) or current is None:
        return False
    if old not in current:
        return False
    count = -1 if params.get("replace_all") else 1
    state[path] = current.replace(old, new, count)
    return True


def collect_step_efficiency_metrics(
    events: Iterable[Mapping[str, Any]],
    *,
    workspace: Path | None = None,
    max_steps: int | None = None,
    initial_snapshot: Mapping[str, Any] | None = None,
    final_snapshot: Mapping[str, Any] | None = None,
    relevant_paths: Iterable[str] = (),
    implementation_paths: Iterable[str] = (),
) -> dict[str, Any]:
    """从已有事件流生成 Phase 6J 的保守、可复核效率指标。"""

    event_list = list(events)
    relevant = {
        path for raw in relevant_paths if (path := _path_identity(raw, workspace)) is not None
    }
    implementation = {
        path for raw in implementation_paths if (path := _path_identity(raw, workspace)) is not None
    }
    initial_texts = _snapshot_texts(initial_snapshot, workspace)
    final_texts = _snapshot_texts(final_snapshot, workspace)
    replay_state = dict(initial_texts)
    replay_possible = bool(initial_texts and final_texts and implementation)

    pending: dict[str, _EfficiencyPendingCall] = {}
    completed_signatures: dict[str, tuple[int, int, str | None]] = {}
    command_history: dict[str, tuple[int, int, bool]] = {}
    read_history: dict[str, tuple[int, int, str | None]] = {}
    failure_signatures: set[tuple[str, str, str]] = set()
    failure_commands: set[tuple[str, tuple[str, str, str], int]] = set()
    seen_failure_events: set[tuple[str, tuple[str, str, str]]] = set()
    failed_path_keys: set[str] = set()
    mutation_generation = 0
    failure_revision = 0
    current_step = 0
    mutation_steps: list[int] = []
    observed_shell_mutations: set[str] = set()
    first_relevant_step: int | None = None
    first_mutation_step: int | None = None
    first_correct_step: int | None = None
    first_public_pass_step: int | None = None
    final_verification_step: int | None = None
    no_progress = 0
    duplicate_reads = 0
    repeated_commands = 0
    redundant_tests = 0
    failed_paths = 0
    repeated_bad_paths = 0
    no_op_mutations = 0
    repeated_failures = 0
    max_step_seen = 0
    terminal_step: int | None = None
    run_finished_status: str | None = None

    for index, raw_event in enumerate(event_list):
        if not isinstance(raw_event, Mapping):
            continue
        event_type = raw_event.get("type")
        if event_type == "step.started":
            value = raw_event.get("step")
            if type(value) is int:
                current_step = value
                max_step_seen = max(max_step_seen, value)
            continue
        if event_type == "step.finished":
            value = raw_event.get("step")
            if type(value) is int:
                max_step_seen = max(max_step_seen, value)
                terminal_step = max(terminal_step or 0, value)
            continue
        if event_type == "run.finished":
            run_finished_status = str(raw_event.get("status", ""))
            value = raw_event.get("steps")
            if type(value) is int:
                terminal_step = max(terminal_step or 0, value)
                max_step_seen = max(max_step_seen, value)
            continue
        if event_type == "tool.call_started":
            tool_name = raw_event.get("tool_name")
            tool_name = tool_name if isinstance(tool_name, str) else ""
            params = raw_event.get("params")
            normalized_params = dict(params) if isinstance(params, Mapping) else {}
            tool_id = raw_event.get("tool_use_id")
            key = str(tool_id) if isinstance(tool_id, str) and tool_id else f"start:{index}"
            signature, command_key = _normalized_call_signature(
                tool_name, normalized_params, workspace
            )
            if command_key is not None and command_key in command_history:
                previous_generation, _, previous_known = command_history[command_key]
                if previous_known and previous_generation == mutation_generation:
                    repeated_commands += 1
            if signature in completed_signatures:
                previous_generation, previous_failure_revision, _ = completed_signatures[signature]
                if (
                    previous_generation == mutation_generation
                    and previous_failure_revision == failure_revision
                ):
                    no_progress += 1
            canonical_test = is_canonical_test_command(tool_name, normalized_params)
            if canonical_test and command_key is not None and command_key in command_history:
                (
                    previous_generation,
                    previous_failure_revision,
                    previous_known,
                ) = command_history[command_key]
                if (
                    previous_known
                    and previous_generation == mutation_generation
                    and previous_failure_revision == failure_revision
                ):
                    redundant_tests += 1
            if canonical_test:
                final_verification_step = current_step or final_verification_step
            pending[key] = _EfficiencyPendingCall(
                tool_name=tool_name,
                params=normalized_params,
                step=current_step,
                mutation_generation=mutation_generation,
                failure_revision=failure_revision,
                signature=signature,
                command_key=command_key,
                path=_event_path(normalized_params, workspace),
                canonical_test=canonical_test,
            )
            continue
        if event_type not in {"tool.call_finished", "tool.call_failed"}:
            continue

        tool_id = raw_event.get("tool_use_id")
        key = str(tool_id) if isinstance(tool_id, str) and tool_id else f"finish:{index}"
        call = pending.get(key)
        if call is None:
            continue
        failed = event_type == "tool.call_failed"
        result_text = _result_text(raw_event, failed=failed)
        if failed:
            error_class = str(raw_event.get("error_class") or "runtime_error")
            error_key = (call.tool_name, error_class, result_text or "")
            failure_event_key = (key, error_key)
            if error_key not in failure_signatures:
                failure_signatures.add(error_key)
                failure_revision += 1
            if failure_event_key not in seen_failure_events:
                if (
                    call.command_key is not None
                    and (call.command_key, error_key, call.mutation_generation) in failure_commands
                ):
                    repeated_failures += 1
                if call.command_key is not None:
                    failure_commands.add((call.command_key, error_key, call.mutation_generation))
                seen_failure_events.add(failure_event_key)
            if _missing_path_failure(call.tool_name, call.params, result_text):
                failed_paths += 1
                path_key = f"{call.tool_name}:{call.path or call.command_key or call.signature}"
                if path_key in failed_path_keys:
                    repeated_bad_paths += 1
                failed_path_keys.add(path_key)
        else:
            semantics = profile_action(call.tool_name, call.params)
            if call.tool_name == "read_file" and call.path is not None:
                previous = read_history.get(call.path)
                if (
                    previous is not None
                    and previous[0] == mutation_generation
                    and previous[1] == failure_revision
                    and _similar_text(previous[2], result_text)
                ):
                    duplicate_reads += 1
                if (
                    first_relevant_step is None
                    and call.path in relevant
                    and result_text is not None
                ):
                    first_relevant_step = call.step or None
                read_history[call.path] = (
                    mutation_generation,
                    failure_revision,
                    result_text,
                )
            if semantics.kind is ActionKind.WRITE:
                path = call.path
                current_before = replay_state.get(path) if path is not None else None
                if call.tool_name == "edit" and call.params.get("old_string") == call.params.get(
                    "new_string"
                ):
                    no_op_mutations += 1
                elif (
                    call.tool_name == "write_file"
                    and path is not None
                    and isinstance(call.params.get("content"), str)
                    and current_before == call.params.get("content")
                ):
                    no_op_mutations += 1
                mutation_generation += 1
                mutation_steps.append(call.step)
                if first_mutation_step is None:
                    first_mutation_step = call.step or None
                if replay_possible:
                    replay_possible = _apply_replayed_mutation(
                        replay_state, call.tool_name, call.params, workspace
                    )
                    if replay_possible and first_correct_step is None:
                        if all(
                            replay_state.get(path) == final_texts.get(path)
                            for path in implementation
                        ):
                            first_correct_step = call.step or None
            if call.canonical_test:
                final_verification_step = call.step or final_verification_step
                if _structured_returncode(raw_event) == 0 and first_public_pass_step is None:
                    first_public_pass_step = call.step or None
        workspace_changes = raw_event.get("workspace_changes")
        changed_paths = (
            [path for path in workspace_changes if isinstance(path, str) and path]
            if call.tool_name == "bash" and isinstance(workspace_changes, list)
            else []
        )
        if changed_paths:
            # Bash 的失败也可能留下部分文件变化；不根据命令或文件内容推断修改意图。
            if key not in observed_shell_mutations:
                observed_shell_mutations.add(key)
                mutation_generation += 1
                mutation_steps.append(call.step)
                if first_mutation_step is None:
                    first_mutation_step = call.step or None
            # 观测只提供路径，不能重放 copy/update 的内容，因此后续正确步无法安全推断。
            replay_possible = False
            first_correct_step = None
        completed_signatures[call.signature] = (
            call.mutation_generation,
            call.failure_revision,
            result_text,
        )
        if call.command_key is not None:
            command_history[call.command_key] = (
                mutation_generation,
                failure_revision,
                True,
            )

    final_mutation_step = mutation_steps[-1] if mutation_steps else None
    max_steps_reached = bool(max_steps is not None and max_step_seen >= max_steps)
    normal_finish_step = (
        terminal_step if run_finished_status == "success" and not max_steps_reached else None
    )
    end_step = terminal_step or max_step_seen or None

    def after(step: int | None) -> int | None:
        return max(0, end_step - step) if step is not None and end_step is not None else None

    return {
        "duplicate_read_count": duplicate_reads,
        "identical_command_repeat_count": repeated_commands,
        "redundant_test_run_count": redundant_tests,
        "failed_path_attempt_count": failed_paths,
        "repeated_bad_path_count": repeated_bad_paths,
        "no_op_mutation_count": no_op_mutations,
        "no_progress_tool_call_count": no_progress,
        "step_repeated_identical_failure_count": repeated_failures,
        "first_relevant_file_found_step": first_relevant_step,
        "first_mutation_step": first_mutation_step,
        "first_correct_implementation_step": first_correct_step,
        "first_public_pass_step": first_public_pass_step,
        "final_mutation_step": final_mutation_step,
        "final_verification_step": final_verification_step,
        "normal_finish_step": normal_finish_step,
        "steps_after_correct_implementation": after(first_correct_step),
        "steps_after_public_pass": after(first_public_pass_step),
        "steps_after_final_mutation": after(final_mutation_step),
        "max_steps_reached": max_steps_reached,
        "normal_finish": normal_finish_step is not None,
        "max_step_observed": max_step_seen,
        "efficiency_metric_notes": {
            "first_correct_implementation_step": (
                "replayed structured writes against final implementation paths"
                if first_correct_step is not None
                else "unavailable without replayable structured writes and case paths"
            ),
            "first_public_pass_step": (
                "structured returncode=0"
                if first_public_pass_step is not None
                else "unavailable because Runtime tool.call_finished has no exit code"
            ),
        },
    }


# 从一条 agent.observer 事件更新恢复和提前结束诊断。
def _consume_observer(
    event: Mapping[str, Any],
    recovery_count: int,
    possible_early_stop: bool | None,
) -> tuple[int, bool | None]:
    """只信任结构化 observer diagnostics，不用失败/成功序列猜 Recovery。"""

    diagnostics = event.get("diagnostics")
    if not isinstance(diagnostics, Mapping):
        return recovery_count, possible_early_stop
    warning = diagnostics.get("warning")
    if warning == "recovery_success":
        recovery_count += 1
    if warning == "possible_early_stop":
        metrics = diagnostics.get("metrics")
        signal = metrics.get("possible_early_stop") if isinstance(metrics, Mapping) else None
        if type(signal) is not bool:
            signal = True
        if signal:
            possible_early_stop = True
        elif possible_early_stop is None:
            possible_early_stop = False
    return recovery_count, possible_early_stop


# 生成一次真实轨迹的全部过程指标。
def collect_metrics(
    events: Iterable[Mapping[str, Any]],
    *,
    workspace: Path | None = None,
    max_steps: int | None = None,
    initial_snapshot: Mapping[str, Any] | None = None,
    final_snapshot: Mapping[str, Any] | None = None,
    relevant_paths: Iterable[str] = (),
    implementation_paths: Iterable[str] = (),
) -> dict[str, Any]:
    """按事件顺序计数并生成独立 trajectory_metrics JSON 对象。"""

    event_list = list(events)
    steps = 0
    tool_call_count = 0
    tool_call_failed_count = 0
    permission_requested_count = 0
    recovery_count = 0
    mutation_generation = 0
    canonical_observations: list[dict[str, Any]] = []
    read_after_write = False
    possible_early_stop: bool | None = None
    run_finished_seen = False
    pending_calls: dict[str, _PendingCall] = {}
    pending_permissions: set[str] = set()
    observed_canonical_calls: set[str] = set()
    failed_calls: set[str] = set()
    completed_mutations: set[str] = set()
    observed_shell_mutations: set[str] = set()
    mutated_paths: set[str] = set()
    verified_paths: set[str] = set()
    late_overwrite_count = 0
    last_mutation_index = -1
    last_canonical_test_index = -1
    current_step = 0

    for index, raw_event in enumerate(event_list):
        if not isinstance(raw_event, Mapping):
            continue
        event_type = raw_event.get("type")
        if event_type == "permission.requested":
            permission_requested_count += 1
            tool_use_id = raw_event.get("tool_use_id")
            pending_permissions.add(
                str(tool_use_id)
                if isinstance(tool_use_id, str) and tool_use_id
                else f"requested:{index}"
            )
            continue
        if event_type in {"permission.granted", "permission.denied"}:
            tool_use_id = raw_event.get("tool_use_id")
            if isinstance(tool_use_id, str) and tool_use_id:
                pending_permissions.discard(tool_use_id)
            continue
        if event_type == "step.finished":
            steps += 1
            continue
        if event_type == "step.started":
            value = raw_event.get("step")
            if type(value) is int:
                current_step = value
            continue
        if event_type == "run.finished":
            run_finished_seen = True
            continue
        if event_type == "agent.observer":
            recovery_count, possible_early_stop = _consume_observer(
                raw_event, recovery_count, possible_early_stop
            )
            continue
        if event_type == "tool.call_started":
            tool_call_count += 1
            tool_name = raw_event.get("tool_name")
            if not isinstance(tool_name, str):
                tool_name = ""
            params = raw_event.get("params")
            normalized_params = dict(params) if isinstance(params, Mapping) else {}
            tool_id = raw_event.get("tool_use_id")
            call_key = str(tool_id) if isinstance(tool_id, str) and tool_id else f"start:{index}"
            pending_calls[call_key] = _PendingCall(
                tool_name=tool_name,
                params=normalized_params,
                generation=mutation_generation,
                canonical_test=is_canonical_test_command(tool_name, normalized_params),
                step=current_step,
            )
            continue
        if event_type not in {"tool.call_finished", "tool.call_failed"}:
            continue

        tool_id = raw_event.get("tool_use_id")
        call_key = str(tool_id) if isinstance(tool_id, str) and tool_id else f"finish:{index}"
        pending = pending_calls.get(call_key)
        if event_type == "tool.call_failed":
            tool_call_failed_count += 1
            failed_calls.add(call_key)
        if (
            pending is not None
            and pending.canonical_test
            and call_key not in observed_canonical_calls
        ):
            canonical_observations.append(
                _test_observation(
                    _structured_returncode(raw_event), pending.generation, pending.step
                )
            )
            observed_canonical_calls.add(call_key)
            last_canonical_test_index = index

        changed_paths: set[str] = set()
        if pending is not None and pending.tool_name == "bash":
            raw_changes = raw_event.get("workspace_changes")
            if isinstance(raw_changes, list):
                changed_paths = {
                    path
                    for raw_path in raw_changes
                    if (path := _path_identity(raw_path, workspace)) is not None
                }
        if changed_paths:
            # 失败事件同样携带部分副作用；先留存 generation，再处理验证事件。
            if call_key not in observed_shell_mutations:
                observed_shell_mutations.add(call_key)
                mutation_generation += 1
            last_mutation_index = index
            for path in changed_paths:
                if path in verified_paths:
                    late_overwrite_count += 1
                mutated_paths.add(path)
                verified_paths.discard(path)

        if event_type == "tool.call_finished":
            tool_name = raw_event.get("tool_name")
            params = pending.params if pending is not None else {}
            semantics = profile_action(
                tool_name if isinstance(tool_name, str) else "",
                params,
            )
            if (
                semantics.kind is ActionKind.WRITE
                and call_key not in failed_calls
                and call_key not in completed_mutations
            ):
                mutation_generation += 1
                completed_mutations.add(call_key)
                path = _event_path(params, workspace)
                if path is not None:
                    if path in verified_paths:
                        late_overwrite_count += 1
                    mutated_paths.add(path)
                    verified_paths.discard(path)
                last_mutation_index = index
            if pending is not None and pending.tool_name == "read_file":
                path = _event_path(params, workspace)
                if path is not None and path in mutated_paths:
                    read_after_write = True
                    verified_paths.add(path)

    # started 但没有 terminal event 的 canonical command 只能保守记为 unknown。
    for call_key, pending in pending_calls.items():
        if pending.canonical_test and call_key not in observed_canonical_calls:
            canonical_observations.append(_test_observation(None, pending.generation, pending.step))
            observed_canonical_calls.add(call_key)

    nonzero_runs = sum(observation["status"] == "fail" for observation in canonical_observations)
    pass_runs = sum(observation["status"] == "pass" for observation in canonical_observations)
    metrics = {
        "steps": steps,
        "tool_call_count": tool_call_count,
        "tool_call_failed_count": tool_call_failed_count,
        "permission_requested_count": permission_requested_count,
        "pending_permissions": len(pending_permissions),
        "recovery_count": recovery_count,
        "mutation_generation": mutation_generation,
        "canonical_test_runs": len(canonical_observations),
        "canonical_test_nonzero_runs": nonzero_runs,
        "canonical_test_pass_runs": pass_runs,
        "canonical_test_observations": canonical_observations,
        "read_after_write": read_after_write,
        "late_overwrite_count": late_overwrite_count,
        "final_full_verification": (
            last_canonical_test_index >= 0 and last_canonical_test_index > last_mutation_index
        ),
        "possible_early_stop": possible_early_stop,
        "run_finished_seen": run_finished_seen,
    }
    # 这些字段来自同一份原始事件流；没有结构化 recovered grant 时保持 NOT_EXERCISED。
    metrics.update(derive_recovery_metrics(event_list))
    metrics.update(
        collect_step_efficiency_metrics(
            event_list,
            workspace=workspace,
            max_steps=max_steps,
            initial_snapshot=initial_snapshot,
            final_snapshot=final_snapshot,
            relevant_paths=relevant_paths,
            implementation_paths=implementation_paths,
        )
    )
    return metrics


# 解析命令行并写出独立 trajectory_metrics.json。
def main() -> int:
    """执行 events.jsonl → trajectory_metrics.json 的离线桥接。"""

    parser = argparse.ArgumentParser(description="Collect Real-Task Acceptance trajectory metrics")
    parser.add_argument("events", type=Path, help="agent events JSONL path")
    parser.add_argument("--output", required=True, type=Path, help="trajectory metrics JSON path")
    parser.add_argument(
        "--workspace",
        type=Path,
        help="optional workspace root for relative/absolute path identity matching",
    )
    parser.add_argument(
        "--config",
        type=Path,
        help="optional prepare_case config for snapshots, max_steps and case metadata",
    )
    args = parser.parse_args()
    try:
        config: dict[str, Any] = {}
        if args.config is not None:
            raw_config = json.loads(args.config.read_text(encoding="utf-8"))
            if not isinstance(raw_config, dict):
                raise ValueError("collector config must be an object")
            config = raw_config
        workspace = args.workspace or (
            Path(str(config["workspace"])) if config.get("workspace") else None
        )
        case_metadata: dict[str, Any] = {}
        case_id = config.get("case_id")
        if isinstance(case_id, str):
            case, _ = load_case(case_id)
            raw_metadata = case.get("efficiency")
            if isinstance(raw_metadata, dict):
                case_metadata = raw_metadata
        configured_max_steps = config.get("max_steps")
        if not isinstance(configured_max_steps, int) and isinstance(case_id, str):
            configured_max_steps = case.get("max_steps")
        final_snapshot = capture_snapshot(workspace) if workspace is not None else None
        metrics = collect_metrics(
            load_events(args.events),
            workspace=workspace,
            max_steps=(
                int(configured_max_steps) if isinstance(configured_max_steps, int) else None
            ),
            initial_snapshot=(
                config.get("initial_snapshot")
                if isinstance(config.get("initial_snapshot"), Mapping)
                else None
            ),
            final_snapshot=final_snapshot,
            relevant_paths=(
                case_metadata.get("relevant_paths", [])
                if isinstance(case_metadata.get("relevant_paths", []), list)
                else []
            ),
            implementation_paths=(
                case_metadata.get("implementation_paths", [])
                if isinstance(case_metadata.get("implementation_paths", []), list)
                else []
            ),
        )
        write_json(args.output, metrics)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"collect metrics failed: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(metrics, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
