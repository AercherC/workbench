"""把真实 Agent 事件流确定性地收敛为 Real-Task Acceptance 过程指标。"""

from __future__ import annotations

import argparse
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
    from .common import write_json
except ImportError:  # pragma: no cover - 仅直接脚本入口使用
    _SUITE_ROOT = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(_SUITE_ROOT))
    from common import write_json

try:  # 复用 Runtime 唯一动作语义表，避免 Eval 再维护一套 mutation 分类。
    from kama_claude.core.actions.model import ActionKind
    from kama_claude.core.actions.semantics import profile_action
except ModuleNotFoundError:  # pragma: no cover - 未安装 editable package 时的脚本兜底
    _REPO_ROOT = Path(__file__).resolve().parents[3]
    sys.path.insert(0, str(_REPO_ROOT / "src"))
    from kama_claude.core.actions.model import ActionKind
    from kama_claude.core.actions.semantics import profile_action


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

    prefix_length = len(_CANONICAL_TEST_TAIL) + 1
    return (
        len(tokens) >= prefix_length
        and _is_python_executable(tokens[0])
        and tuple(tokens[1:prefix_length]) == _CANONICAL_TEST_TAIL
        and _is_redirection_suffix(tokens[prefix_length:])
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
def _test_observation(returncode: int | None, generation: int) -> dict[str, Any]:
    """退出码缺失时保留 unknown，避免把 Runtime tool failure 冒充业务 test failure。"""

    if returncode is None:
        status = "unknown"
    elif returncode == 0:
        status = "pass"
    else:
        status = "fail"
    return {
        "status": status,
        "returncode": returncode,
        "mutation_generation": generation,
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
) -> dict[str, Any]:
    """按事件顺序计数并生成独立 trajectory_metrics JSON 对象。"""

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
    mutated_paths: set[str] = set()

    for index, raw_event in enumerate(events):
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
                _test_observation(_structured_returncode(raw_event), pending.generation)
            )
            observed_canonical_calls.add(call_key)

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
                    mutated_paths.add(path)
            elif pending is not None and pending.tool_name == "read_file":
                path = _event_path(params, workspace)
                if path is not None and path in mutated_paths:
                    read_after_write = True

    # started 但没有 terminal event 的 canonical command 只能保守记为 unknown。
    for call_key, pending in pending_calls.items():
        if pending.canonical_test and call_key not in observed_canonical_calls:
            canonical_observations.append(_test_observation(None, pending.generation))
            observed_canonical_calls.add(call_key)

    nonzero_runs = sum(
        observation["status"] == "fail" for observation in canonical_observations
    )
    pass_runs = sum(
        observation["status"] == "pass" for observation in canonical_observations
    )
    return {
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
        "possible_early_stop": possible_early_stop,
        "run_finished_seen": run_finished_seen,
    }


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
    args = parser.parse_args()
    try:
        metrics = collect_metrics(load_events(args.events), workspace=args.workspace)
        write_json(args.output, metrics)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"collect metrics failed: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(metrics, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
