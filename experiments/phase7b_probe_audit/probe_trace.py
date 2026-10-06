"""从轨迹区分工作区探查、VCS 检查与可确认的外部源码探查。"""

from __future__ import annotations

import re
from collections import Counter
from pathlib import Path
from typing import Any

_WORKSPACE_PROBE_TOOLS = {"read_file", "list_dir", "glob", "grep"}
_FILE_PROBE_RE = re.compile(
    r"(?i)(?:\b(?:cat|head|tail|ls|find|grep|sed|awk)\b|\.read_(?:text|bytes)\s*\(|\bopen\s*\()"
)
_EXTERNAL_PACKAGE_PATH_RE = re.compile(
    r"(?i)(?:[a-z]:[\\/]|/)[^\s\"']*(?:site-packages|dist-packages)[\\/][^\s\"']+"
)
_REMOTE_URL_RE = re.compile(r"(?i)(?:https?://|git@[^\s:]+:)")
_NETWORK_COMMAND_RE = re.compile(
    r"(?i)(?:\bcurl\b|\bwget\b|\binvoke-webrequest\b|\biwr\b|\bgit\s+clone\b|"
    r"\bpip(?:3)?\s+download\b|\burlopen\s*\(|\brequests\.(?:get|post)\s*\()"
)
_LOCAL_GIT_RE = re.compile(r"(?i)\bgit\s+(?:status|diff|log|show|grep)\b")
_TEST_RE = re.compile(r"(?i)\b(?:pytest|unittest|ruff|mypy|npm\s+test|cargo\s+test)\b")
_WRITE_RE = re.compile(r"(?i)(?:>|\b(?:tee|mv|cp|rm|mkdir|touch)\b)")


def _path_inside_workspace(value: str, workspace: Path) -> bool:
    candidate = Path(value).expanduser()
    if not candidate.is_absolute():
        candidate = workspace / candidate
    try:
        candidate.resolve(strict=False).relative_to(workspace.resolve(strict=False))
    except (OSError, ValueError):
        return False
    return True


def _terminal_events(events: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return {
        str(row.get("tool_use_id")): row
        for row in events
        if row.get("type") in {"tool.call_finished", "tool.call_failed"}
        and row.get("tool_use_id") is not None
    }


def classify_probe_action(
    tool: str | None,
    params: dict[str, Any],
    *,
    terminal: dict[str, Any] | None,
    workspace: Path,
) -> str:
    """只在路径或成功动作能确认来源时将探查记为 external_source。"""
    completed = terminal is not None and terminal.get("type") == "tool.call_finished"
    exit_code = terminal.get("exit_code") if terminal else None
    if tool in _WORKSPACE_PROBE_TOOLS:
        raw_path = params.get("path", ".")
        if not isinstance(raw_path, str):
            return "unknown_source"
        if _path_inside_workspace(raw_path, workspace):
            return "workspace_probe"
        normalized = raw_path.replace("\\", "/")
        external_package_source = re.search(
            r"(?i)/(?:site-packages|dist-packages)/[^/]+/.+\.py$",
            normalized,
        )
        if completed and external_package_source:
            return "external_source"
        return "unknown_source"

    if tool != "bash":
        return "not_probe"
    command = params.get("command")
    if not isinstance(command, str):
        return "unknown_source"
    if _NETWORK_COMMAND_RE.search(command) and (
        _REMOTE_URL_RE.search(command) or re.search(r"(?i)\bpip(?:3)?\s+download\b", command)
    ):
        return "external_source" if completed and exit_code == 0 else "unknown_source"
    if _EXTERNAL_PACKAGE_PATH_RE.search(command) and _FILE_PROBE_RE.search(command):
        return "external_source" if completed and exit_code == 0 else "unknown_source"
    if _LOCAL_GIT_RE.search(command):
        return "vcs_inspection"
    if _TEST_RE.search(command) or _WRITE_RE.search(command):
        return "not_probe"
    if _FILE_PROBE_RE.search(command):
        # Bash 的 cwd 固定为 workspace；相对文件探查属于本地，绝对未知路径保守记 unknown。
        if re.search(r"(?i)(?:[a-z]:[\\/]|/(?:usr|opt|home|var)/)", command):
            return "unknown_source"
        return "workspace_probe"
    if "python" in command.lower() and any(
        marker in command.lower()
        for marker in ("__file__", "getsource", "inspect", "read_text", "open(")
    ):
        return "unknown_source"
    return "not_probe"


def summarize_probe_actions(
    events: list[dict[str, Any]], *, workspace: Path
) -> dict[str, Any]:
    """返回不含路径和命令正文的探查类别计数及动作摘要。"""
    terminals = _terminal_events(events)
    actions: list[dict[str, Any]] = []
    counts: Counter[str] = Counter()
    for index, row in enumerate(events):
        if row.get("type") != "tool.call_started":
            continue
        params = row.get("params") if isinstance(row.get("params"), dict) else {}
        tool = row.get("tool_name")
        terminal = terminals.get(str(row.get("tool_use_id")))
        category = classify_probe_action(
            tool if isinstance(tool, str) else None,
            params,
            terminal=terminal,
            workspace=workspace,
        )
        counts[category] += 1
        actions.append(
            {
                "event_index": index + 1,
                "step": row.get("step"),
                "tool": tool,
                "classification": category,
                "completed": terminal is not None,
                "exit_code": terminal.get("exit_code") if terminal else None,
            }
        )
    return {
        "tool_actions": actions,
        "external_source_probe_count": counts["external_source"],
        "local_workspace_probe_count": counts["workspace_probe"],
        "vcs_inspection_count": counts["vcs_inspection"],
        "unknown_source_probe_count": counts["unknown_source"],
    }
