"""
Workspace 差异补丁生成器（双维度评测 Phase A）。

职责：对比 trial 初始快照与结束时的 workspace，产出 workspace_diff.patch 与变更文件清单。
架构位置：位于 Eval Trace 层，由 trial 落盘阶段调用（必须在 env.cleanup 之前）。
主要流程：遍历快照键与 workspace 现存文件 → 按统一 diff 格式逐文件生成补丁文本。

设计约束：
- 纯文本 diff（difflib.unified_diff），不依赖 git；二进制/不可解码文件只记录变更事实，
  不生成内容级补丁（标注 [binary or undecodable]）；
- 输出同时是 Plan Drift 检测的数据来源（changed_files / added_files / removed_files）。
- `.git`、`.venv` 与常见测试缓存目录按路径段过滤，与 Bash 快照的目录过滤保持一致；
- 评测侧仍额外过滤根路径 `.eval_*` / `.kama*`、末级 `.eval_*` 名称及 `*.pyc` / `*.pyo`。
  Runtime 另行跳过任意层级的 `.eval_sessions` 目录；这些边界不改变 Runtime 观测语义。
"""

from __future__ import annotations

import difflib
from pathlib import Path

# 评测计数筛选最终 diff 与 Bash 原始观察；Runtime 仍按 Bash 自身规则采集快照。
HARNESS_FILE_PREFIXES = (".eval_", ".kama")
WORKSPACE_DIFF_IGNORED_DIRECTORIES = frozenset(
    {".git", ".venv", ".pytest_cache", "__pycache__", ".mypy_cache", ".ruff_cache"}
)
GENERATED_TEST_SUFFIXES = (".pyc", ".pyo")


# 识别最终 diff 与评测计数共同排除的控制、环境及生成路径。
def is_evaluator_generated_path(rel: str) -> bool:
    normalized = rel.replace("\\", "/")
    parts = normalized.split("/")
    name = parts[-1]
    return (
        normalized.startswith(HARNESS_FILE_PREFIXES)
        or name.startswith(".eval_")
        or any(part in WORKSPACE_DIFF_IGNORED_DIRECTORIES for part in parts)
        or name.endswith(GENERATED_TEST_SUFFIXES)
    )


def _read_text(path: Path) -> str | None:
    """读取文本内容；不可解码返回 None（二进制语义）。"""
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None


# 对初始快照与结束 workspace 应用同一文件分类后生成可评分补丁。
def compute_workspace_diff(
    initial_snapshot: dict[str, str],
    workspace: Path,
) -> tuple[str, dict[str, list[str]]]:
    """对比初始快照与当前 workspace，返回 (patch 文本, 变更清单)。

    变更清单 keys：changed / added / removed（posix 相对路径，排序稳定）。
    """
    baseline = {
        rel: content
        for rel, content in initial_snapshot.items()
        if not is_evaluator_generated_path(rel)
    }
    current: dict[str, str | None] = {}
    for p in sorted(workspace.rglob("*")):
        if p.is_file():
            rel = p.relative_to(workspace).as_posix()
            if is_evaluator_generated_path(rel):
                continue
            current[rel] = _read_text(p)

    changed: list[str] = []
    added: list[str] = [rel for rel in current if rel not in baseline]
    removed: list[str] = [rel for rel in baseline if rel not in current]

    lines: list[str] = []
    for rel in sorted(set(baseline) | set(current)):
        old = baseline.get(rel)
        new = current.get(rel)
        if old == new:
            continue
        if rel in baseline and rel in current:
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
