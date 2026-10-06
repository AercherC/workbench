"""回归保护 Phase 7B 探查来源分类，不把本地仓库活动称为外部探查。"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from experiments.phase7b_probe_audit.probe_trace import summarize_probe_actions


# HC02 历史轨迹 93393a… 的源码读取与 VCS 检查形态；原命令和路径不固化到测试。
def test_historical_hc02_workspace_reads_and_git_are_not_external(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    events: list[dict[str, Any]] = [
        {
            "type": "tool.call_started",
            "tool_use_id": "hc02-read",
            "tool_name": "read_file",
            "params": {"path": "click/types.py"},
        },
        {
            "type": "tool.call_finished",
            "tool_use_id": "hc02-read",
            "exit_code": 0,
        },
        {
            "type": "tool.call_started",
            "tool_use_id": "hc02-vcs",
            "tool_name": "bash",
            "params": {"command": "git diff -- click/types.py"},
        },
        {
            "type": "tool.call_finished",
            "tool_use_id": "hc02-vcs",
            "exit_code": 0,
        },
    ]

    summary = summarize_probe_actions(events, workspace=workspace)

    assert summary["external_source_probe_count"] == 0
    assert summary["local_workspace_probe_count"] == 1
    assert summary["vcs_inspection_count"] == 1


# HC04 历史轨迹 77c9d3… 含明确的 workspace 外 installed-source 查询形态。
def test_historical_hc04_external_package_source_read_is_counted(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    package_source = tmp_path / "runtime" / "Lib" / "site-packages" / "sample" / "core.py"
    event = {
        "type": "tool.call_started",
        "tool_use_id": "hc04-external-source",
        "tool_name": "bash",
        "params": {"command": f'grep -n "symbol" "{package_source}"'},
    }
    events = [event, {"type": "tool.call_finished", "tool_use_id": "hc04-external-source", "exit_code": 0}]

    summary = summarize_probe_actions(events, workspace=workspace)

    assert summary["external_source_probe_count"] == 1
    assert summary["unknown_source_probe_count"] == 0


def test_unlocated_python_source_inspection_stays_unknown(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    events = [
        {
            "type": "tool.call_started",
            "tool_use_id": "unlocated-inspection",
            "tool_name": "bash",
            "params": {"command": "python -c 'import inspect; print(inspect.getsource(module))'"},
        },
        {
            "type": "tool.call_finished",
            "tool_use_id": "unlocated-inspection",
            "exit_code": 0,
        },
    ]

    summary = summarize_probe_actions(events, workspace=workspace)

    assert summary["external_source_probe_count"] == 0
    assert summary["unknown_source_probe_count"] == 1
