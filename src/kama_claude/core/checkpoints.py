"""
git checkpoints / rewind（D3，设计文档）。

职责：在 git 仓库工作区内创建里程碑检查点（kama: checkpoint 前缀 commit）、
列出检查点、把工作区回退到指定检查点；并提供 CheckpointCommitter 协作者——
由 AgentLoop 在"结构化写之后验证通过"的步骤上触发，为长任务提供免费回退点。
架构位置：位于 Core 核心运行层；Committer 由 runner 装配注入 AgentLoop，
rewind 由 IPC workspace.rewind 处理器调用。

设计边界：
- 仅文件产物可回退（git reset --hard），bash 的外部副作用不追踪——与
  Claude Code 2.0 checkpoints 语义一致的显式边界；
- 污染控制（R2）：开关默认 off；commit 固定 kama: 前缀消息，用户可按前缀过滤；
- 非 git 仓库 / git 不可用 / 无变更 / git 报错一律静默跳过——checkpoint
  永不阻断 run 主流程；
- 回退目标只允许本模块创建的 checkpoint commit（防止任意 sha 注入）。
"""

from __future__ import annotations

import asyncio
import logging
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

from kama_claude.core.bus.events import LogLineEvent
from kama_claude.core.events.bus import EventBus

logger = logging.getLogger(__name__)

# checkpoint commit 的固定消息前缀（rewind 只认这个前缀的 commit；用户按此过滤历史）
CHECKPOINT_PREFIX = "kama: checkpoint"

# git 子进程时限：checkpoint 落在 act 步内，必须 bounded
_GIT_TIMEOUT_S = 30

_CHILD_CREATION_FLAGS = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0


@dataclass
class CheckpointInfo:
    """一个检查点 commit 的最小事实集。"""

    sha: str        # 完整 sha（rewind 目标）
    short: str      # 短 sha（展示用）
    message: str    # 完整 commit message（kama: checkpoint <run_id> <step>）


def _now_iso() -> str:
    import datetime

    return datetime.datetime.now(datetime.UTC).isoformat()


# 定位 git 可执行文件；缺失返回 None（所有操作静默跳过）
def _resolve_git() -> str | None:
    return shutil.which("git")


# 运行 git 子进程，返回 (returncode, stdout)；git 不可用返回 (128, "")
async def _run_git(workspace: Path | None, args: list[str]) -> tuple[int, str]:
    git = _resolve_git()
    if git is None:
        return 128, ""
    proc = await asyncio.create_subprocess_exec(
        git,
        *args,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        cwd=str(workspace) if workspace is not None else None,
        creationflags=_CHILD_CREATION_FLAGS,
    )
    try:
        stdout, _stderr = await asyncio.wait_for(proc.communicate(), timeout=_GIT_TIMEOUT_S)
    except TimeoutError:
        proc.kill()
        await proc.communicate()
        return 124, ""
    return proc.returncode or 0, stdout.decode("utf-8", errors="replace")


# 工作区（或 daemon cwd）是否为 git 仓库工作树
async def is_git_repo(workspace: Path | None) -> bool:
    code, _ = await _run_git(workspace, ["rev-parse", "--is-inside-work-tree"])
    return code == 0


# 创建里程碑检查点：git add -A + 固定前缀 commit。
# 非 git 仓库 / 无变更 / git 失败一律返回 None（静默跳过，绝不阻断 run）。
# 返回新建检查点信息；workspace 为 None 时以 daemon cwd 为仓库根。
async def commit_checkpoint(
    workspace: Path | None, run_id: str, step: int
) -> CheckpointInfo | None:
    if not await is_git_repo(workspace):
        return None
    code, status_out = await _run_git(workspace, ["status", "--porcelain"])
    if code != 0:
        return None
    # status --porcelain 输出为空 = 工作树干净（含无未跟踪文件），无需 checkpoint
    if not status_out.strip():
        return None

    message = f"{CHECKPOINT_PREFIX} {run_id} {step}"
    add_code, _ = await _run_git(workspace, ["add", "-A"])
    if add_code != 0:
        logger.warning("checkpoint: git add -A failed workspace=%s", workspace)
        return None
    commit_code, _ = await _run_git(workspace, ["commit", "-m", message])
    if commit_code != 0:
        logger.warning("checkpoint: git commit failed workspace=%s", workspace)
        return None

    code, out = await _run_git(workspace, ["rev-parse", "HEAD"])
    if code != 0:
        return None
    sha = out.strip()
    short = sha[:7]
    logger.info("checkpoint: created %s (run_id=%s step=%d)", short, run_id, step)
    return CheckpointInfo(sha=sha, short=short, message=message)


# 列出检查点（最新在前）；非仓库或无检查点返回空表
async def list_checkpoints(workspace: Path | None, limit: int = 20) -> list[CheckpointInfo]:
    if not await is_git_repo(workspace):
        return []
    code, out = await _run_git(
        workspace,
        ["log", f"--grep=^{CHECKPOINT_PREFIX}", "-n", str(limit),
         "--format=%H%x1f%h%x1f%s"],
    )
    if code != 0:
        return []
    checkpoints: list[CheckpointInfo] = []
    for line in out.splitlines():
        if not line.strip():
            continue
        parts = line.split("\x1f")
        if len(parts) == 3:
            checkpoints.append(CheckpointInfo(sha=parts[0], short=parts[1], message=parts[2]))
    return checkpoints


# 回退工作区到指定检查点：reset --hard 并返回该检查点信息。
# 只允许回退到本模块创建的 checkpoint commit（在检查点列表中校验），拒绝任意 sha。
async def rewind_to_checkpoint(workspace: Path | None, target_sha: str) -> CheckpointInfo:
    checkpoints = await list_checkpoints(workspace, limit=1000)
    target = next((c for c in checkpoints if c.sha == target_sha), None)
    if target is None:
        raise ValueError(f"not a kama checkpoint: {target_sha!r}")
    code, _ = await _run_git(workspace, ["reset", "--hard", target_sha])
    if code != 0:
        raise RuntimeError(f"git reset --hard failed (exit {code})")
    logger.info("checkpoint: rewound to %s", target.short)
    return target


# 里程碑检查点协作者：AgentLoop 在"写后验证通过"的步骤上触发；
# 非 git 仓库 / 开关关闭（未注入）时零开销。提交成功时旁路发布 log.line 事件。
class CheckpointCommitter:
    """把验证里程碑固化为 git checkpoint（详见模块 docstring 的设计边界）。"""

    def __init__(self, workspace: Path | None, *, bus: EventBus | None = None) -> None:
        self._workspace = workspace
        self._bus = bus

    # 在当前步骤上创建检查点；失败静默（含非仓库）
    async def commit_milestone(self, run_id: str, step: int) -> None:
        info = await commit_checkpoint(self._workspace, run_id, step)
        if info is None:
            return
        if self._bus is not None:
            await self._bus.publish(
                LogLineEvent(
                    run_id=run_id,
                    level="INFO",
                    source="checkpoint",
                    message=f"checkpoint {info.short} created at step {step}",
                    ts=_now_iso(),
                )
            )
