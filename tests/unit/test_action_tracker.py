"""
ActionSemanticsTracker 的按文件 read-back 验证测试。

这些用例锁定 mutation-scoped verification 的状态变化，避免把普通 read_file
或失败 observation 错当成全局验证。
"""

from __future__ import annotations

from pathlib import Path

from kama_claude.core.actions.tracker import ActionSemanticsTracker


def _finish(
    tracker: ActionSemanticsTracker,
    tool_name: str,
    tool_use_id: str,
    params: dict[str, object],
    *,
    ok: bool = True,
    error_class: str | None = None,
) -> None:
    """按真实生命周期顺序完成一次工具调用。"""
    tracker.on_tool_started(tool_name, params, tool_use_id)
    tracker.on_tool_finished(tool_use_id, ok=ok, error_class=error_class)


def test_same_path_readback_verifies_only_that_mutation(tmp_path: Path) -> None:
    """相对路径写入后用 workspace 外观不同的绝对路径读回，应完成验证。"""
    target = tmp_path / "mini.py"
    tracker = ActionSemanticsTracker(workspace=tmp_path)

    _finish(tracker, "edit", "edit-1", {"path": ".\\mini.py"})
    assert tracker.mutated_without_verify() is True
    _finish(tracker, "read_file", "read-1", {"path": str(target)})

    snapshot = tracker.snapshot()
    assert tracker.mutated_without_verify() is False
    assert snapshot.verification_events >= 1
    assert snapshot.verified_since_mutation is True
    assert snapshot.verified_after_structured_mutation is True


def test_different_path_read_does_not_verify_mutation(tmp_path: Path) -> None:
    """读回另一文件不能清除目标文件的 pending verification。"""
    tracker = ActionSemanticsTracker(workspace=tmp_path)

    _finish(tracker, "write_file", "edit-1", {"path": "a.py"})
    _finish(tracker, "read_file", "read-1", {"path": "b.py"})

    assert tracker.mutated_without_verify() is True
    assert tracker.snapshot().verification_events == 0


def test_failed_read_does_not_clear_pending_path(tmp_path: Path) -> None:
    """失败 observation 没有提供可采信的 read-back 事实，pending 必须保留。"""
    tracker = ActionSemanticsTracker(workspace=tmp_path)

    _finish(tracker, "write_file", "edit-1", {"path": "a.py"})
    _finish(
        tracker,
        "read_file",
        "read-1",
        {"path": str(tmp_path / "a.py")},
        ok=False,
        error_class="runtime_error",
    )

    assert tracker.mutated_without_verify() is True
    assert tracker.snapshot().verification_events == 0


def test_remutation_invalidates_previous_readback(tmp_path: Path) -> None:
    """同一路径再次成功修改后，历史 read-back 不得永久保留为验证。"""
    tracker = ActionSemanticsTracker(workspace=tmp_path)
    target = str(tmp_path / "a.py")

    _finish(tracker, "edit", "edit-1", {"path": "a.py"})
    _finish(tracker, "read_file", "read-1", {"path": target})
    assert tracker.mutated_without_verify() is False

    _finish(tracker, "edit", "edit-2", {"path": target})
    assert tracker.mutated_without_verify() is True


def test_multifile_readback_is_partial_until_all_paths_are_read(tmp_path: Path) -> None:
    """多文件修改只读回其中一部分时，未读文件仍阻止结束。"""
    tracker = ActionSemanticsTracker(workspace=tmp_path)

    _finish(tracker, "write_file", "edit-a", {"path": "a.py"})
    _finish(tracker, "write_file", "edit-b", {"path": "b.py"})
    _finish(tracker, "read_file", "read-a", {"path": str(tmp_path / "a.py")})
    assert tracker.mutated_without_verify() is True

    _finish(tracker, "read_file", "read-b", {"path": str(tmp_path / "b.py")})
    assert tracker.mutated_without_verify() is False


def test_strong_verification_still_clears_all_pending_paths(tmp_path: Path) -> None:
    """已有 pytest 等强验证继续一次性覆盖当前全部结构化改动。"""
    tracker = ActionSemanticsTracker(workspace=tmp_path)

    _finish(tracker, "write_file", "edit-a", {"path": "a.py"})
    _finish(tracker, "write_file", "edit-b", {"path": "b.py"})
    _finish(tracker, "bash", "test-1", {"command": "pytest -q"})

    snapshot = tracker.snapshot()
    assert tracker.mutated_without_verify() is False
    assert snapshot.verification_events == 1
    assert snapshot.verified_after_structured_mutation is True


def test_windows_style_path_spellings_share_one_identity(tmp_path: Path) -> None:
    """已有 resolver 应统一 .\\、绝对路径和大小写差异，Tracker 不复制路径规则。"""
    target = tmp_path / "mini.py"
    tracker = ActionSemanticsTracker(workspace=tmp_path)

    _finish(tracker, "write_file", "edit-1", {"path": ".\\mini.py"})
    _finish(tracker, "read_file", "read-1", {"path": str(target).upper()})

    assert tracker.mutated_without_verify() is False

