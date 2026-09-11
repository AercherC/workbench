"""
Workspace 差异补丁生成器（双维度评测 Phase A）。

职责：对比 trial 初始快照与结束时的 workspace，产出 workspace_diff.patch 与变更文件清单。
架构位置：位于 Eval Trace 层，由 trial 落盘阶段调用（必须在 env.cleanup 之前）。
主要流程：遍历快照键与 workspace 现存文件 → 按统一 diff 格式逐文件生成补丁文本。

设计约束：
- 纯文本 diff（difflib.unified_diff），不依赖 git；二进制/不可解码文件只记录变更事实，
  不生成内容级补丁（标注 [binary or undecodable]）；
- 输出同时是 Plan Drift 检测的数据来源（changed_files / added_files / removed_files）。
"""

from __future__ import annotations

import difflib
from pathlib import Path


# harness 自身落盘在 workspace 根的文件，不属于 Agent 的改动，diff 时排除
# （否则 request/result 载荷会被当成 Agent 新增文件，污染 changed_files 与 plan drift 检测）
HARNESS_FILE_PREFIXES = (".eval_", ".kama", ".eval_sessions")


def _is_harness_file(rel: str) -> bool:
    name = rel.rsplit("/", 1)[-1]
    return rel.startswith(HARNESS_FILE_PREFIXES) or name.startswith(".eval_")


def _read_text(path: Path) -> str | None:
    """读取文本内容；不可解码返回 None（二进制语义）。"""
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None


def compute_workspace_diff(
    initial_snapshot: dict[str, str],
    workspace: Path,
) -> tuple[str, dict[str, list[str]]]:
    """对比初始快照与当前 workspace，返回 (patch 文本, 变更清单)。

    变更清单 keys：changed / added / removed（posix 相对路径，排序稳定）。
    """
    current: dict[str, str | None] = {}
    for p in sorted(workspace.rglob("*")):
        if p.is_file():
            rel = p.relative_to(workspace).as_posix()
            if _is_harness_file(rel):
                continue
            current[rel] = _read_text(p)

    changed: list[str] = []
    added: list[str] = [rel for rel in current if rel not in initial_snapshot]
    removed: list[str] = [rel for rel in initial_snapshot if rel not in current]

    lines: list[str] = []
    for rel in sorted(set(initial_snapshot) | set(current)):
        old = initial_snapshot.get(rel)
        new = current.get(rel)
        if old == new:
            continue
        if rel in initial_snapshot and rel in current:
            changed.append(rel)
        if new is None:
            # 删除，或现存内容不可解码（二进制语义）：只记录事实，不生成内容级补丁
            lines.append(f"diff --kama a/{rel} b/{rel}")
            lines.append(f"deleted file or now undecodable: {rel}")
            lines.append("")
            continue
        diff = difflib.unified_diff(
            (old or "").splitlines(keepends=True),
            new.splitlines(keepends=True),
            fromfile=f"a/{rel}" if old is not None else "/dev/null",
            tofile=f"b/{rel}",
        )
        lines.extend(diff)
        if not diff:
            lines.append(f"diff --kama a/{rel} b/{rel}")
            lines.append("(no textual diff)")

    patch = "\n".join(lines)
    if patch and not patch.endswith("\n"):
        patch += "\n"
    return patch, {"changed": sorted(changed), "added": sorted(added), "removed": sorted(removed)}
