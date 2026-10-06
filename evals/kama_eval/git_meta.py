"""
Git 复现元数据收集（D0: Baseline Freeze）。

职责：从项目根读取 git HEAD 与 dirty 状态，供 manifest / baseline 记录可复现性。
设计约束：
- 非 git 仓库必须显式标记 git_available=false、git_commit=null，绝不静默失败；
- 不抛出、不阻塞评测（任何 git 调用异常都降级为不可用）；
- 只返回布尔 / 字符串 / None，绝不返回完整 PATH 或敏感环境信息。
"""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any


def git_info(root: Path) -> dict[str, Any]:
    """读取项目根的 git 复现元数据。

    返回固定三字段：
    - git_available: 是否为 git 仓库（bool）
    - git_commit: HEAD 的完整 commit hash（str | None）
    - git_dirty: 工作区是否有未提交改动（bool）

    非 git 目录或任何 git 调用异常 → git_available=False / git_commit=None / git_dirty=False。
    """

    def _run(args: list[str]) -> subprocess.CompletedProcess[str] | None:
        try:
            return subprocess.run(
                ["git", "-C", str(root), *args],
                capture_output=True,
                text=True,
                timeout=5,
            )
        except (OSError, subprocess.SubprocessError):
            return None

    # 1) 是否处于 git 工作树内（比判断 .git 目录存在更稳健，兼容子模块/父目录仓库）
    inside = _run(["rev-parse", "--is-inside-work-tree"])
    if inside is None or inside.returncode != 0 or inside.stdout.strip() != "true":
        return {"git_available": False, "git_commit": None, "git_dirty": False}

    # 2) HEAD commit（仓库正常但不含任何 commit 时允许为 None）
    commit = _run(["rev-parse", "HEAD"])
    git_commit = commit.stdout.strip() if commit and commit.returncode == 0 else None

    # 3) dirty 判定：git status --porcelain 有任意输出即视为有未提交改动
    status = _run(["status", "--porcelain"])
    git_dirty = bool(status and status.stdout.strip())

    return {"git_available": True, "git_commit": git_commit, "git_dirty": git_dirty}
