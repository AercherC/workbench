"""
git checkpoints（D3）单元测试。

职责：约束三条不变量——checkpoint 只在 git 仓库内创建且无变更时静默跳过、
消息固定 kama: checkpoint 前缀且可被 list 复原、rewind 只接受本模块创建的
checkpoint（拒绝任意 sha）。全部用临时 git 仓库真跑 git，不 mock 子进程。
架构位置：位于测试层；git 缺失的环境跳过（与 bash 工具的解析哲学一致）。
主要流程：tmp 目录 git init → 写文件 → commit_checkpoint/list/rewind → 断言产物。
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from kama_claude.core.checkpoints import (
    CHECKPOINT_PREFIX,
    CheckpointCommitter,
    commit_checkpoint,
    list_checkpoints,
    rewind_to_checkpoint,
)

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="git not available")


# 初始化一个带 user 配置的临时 git 仓库并返回其路径
def _init_repo(tmp_path: Path, name: str) -> Path:
    repo = tmp_path / name
    repo.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.email", "test@kama.local"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.name", "test"], cwd=repo, check=True)
    return repo


# 在仓库内写一个文件（UTF-8）
def _write(repo: Path, name: str, content: str) -> None:
    (repo / name).write_text(content, encoding="utf-8")


# 读取仓库内文件内容
def _read(repo: Path, name: str) -> str:
    return (repo / name).read_text(encoding="utf-8")


# 功能：非 git 仓库内 commit_checkpoint 静默返回 None，不抛异常
# 设计：checkpoint 永不阻断 run 主流程是硬边界；无 .git 的目录是最常见跳过场景
async def test_commit_skips_non_repo(tmp_path: Path) -> None:
    plain = tmp_path / "plain"
    plain.mkdir()
    assert await commit_checkpoint(plain, "r1", 1) is None


# 功能：工作树干净（无变更）时静默跳过，不产生空 commit
# 设计：纯验证步骤也会触发里程碑提交（loop 侧只看 verified_after），
#       跳过空变更把"每步都 commit"的噪声收敛为零
async def test_commit_skips_clean_tree(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path, "clean")
    _write(repo, "a.txt", "hello")
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=repo, check=True)
    assert await commit_checkpoint(repo, "r1", 1) is None


# 功能：有变更时创建 checkpoint，消息含固定前缀 + run_id + step，且包含新增文件
# 设计：消息前缀是 rewind 白名单与用户过滤历史的唯一依据；git status/commit 真跑
#       验证 add -A 捕获未跟踪文件
async def test_commit_creates_checkpoint(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path, "repo1")
    _write(repo, "new.txt", "content")
    info = await commit_checkpoint(repo, "run-abc", 7)

    assert info is not None
    assert info.message == f"{CHECKPOINT_PREFIX} run-abc 7"
    assert len(info.sha) == 40
    # 新文件确实进了这个 commit
    show = subprocess.run(
        ["git", "show", "--name-only", "--format=", info.sha],
        cwd=repo, capture_output=True, text=True, check=True,
    )
    assert "new.txt" in show.stdout.splitlines()


# 功能：list_checkpoints 最新在前，且只含 kama: checkpoint 前缀的 commit
# 设计：用户的普通 commit（init 等）绝不能进入 rewind 白名单——前缀过滤是
#       rewind 安全边界的数据来源
async def test_list_returns_checkpoints_newest_first(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path, "repo2")
    subprocess.run(["git", "commit", "-q", "--allow-empty", "-m", "init"], cwd=repo, check=True)
    _write(repo, "a.txt", "v1")
    first = await commit_checkpoint(repo, "r1", 1)
    _write(repo, "a.txt", "v2")
    second = await commit_checkpoint(repo, "r1", 2)

    assert first is not None and second is not None
    listed = await list_checkpoints(repo)
    assert [c.sha for c in listed] == [second.sha, first.sha]
    assert all(c.message.startswith(CHECKPOINT_PREFIX) for c in listed)


# 功能：rewind 把工作区恢复到目标 checkpoint 的文件状态
# 设计：用两个 checkpoint 之间的内容差异验证 reset --hard 的真实效果——
#       这是"人为错误路径恢复"实验的离线等价物
async def test_rewind_restores_file_state(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path, "repo3")
    _write(repo, "code.txt", "good")
    first = await commit_checkpoint(repo, "r1", 1)
    assert first is not None
    # 模拟错误路径：文件被改坏
    _write(repo, "code.txt", "corrupted")
    await commit_checkpoint(repo, "r1", 2)

    target = await rewind_to_checkpoint(repo, first.sha)
    assert target.sha == first.sha
    assert _read(repo, "code.txt") == "good"


# 功能：rewind 拒绝非 checkpoint 的任意 sha 与垃圾输入
# 设计：rewind 是破坏性操作（reset --hard），目标必须在 checkpoint 白名单内——
#       防止把用户历史 commit 或任意字符串当回退点
async def test_rewind_rejects_non_checkpoint_target(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path, "repo4")
    subprocess.run(["git", "commit", "-q", "--allow-empty", "-m", "user commit"], cwd=repo, check=True)
    user_sha = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=repo, capture_output=True, text=True, check=True
    ).stdout.strip()

    with pytest.raises(ValueError):
        await rewind_to_checkpoint(repo, user_sha)
    with pytest.raises(ValueError):
        await rewind_to_checkpoint(repo, "deadbeef")
    with pytest.raises(ValueError):
        await rewind_to_checkpoint(repo, "")


# 功能：Committer 协作者提交成功时发布 log.line 事件，跳过时不发布
# 设计：checkpoint 的可观测面走既有 log.line 族（TUI/eval 可见），不新增事件类型；
#       None 结果（非仓库/干净树）必须静默
async def test_committer_publishes_log_event(tmp_path: Path) -> None:
    from kama_claude.core.bus.events import LogLineEvent
    from kama_claude.core.events.bus import EventBus

    repo = _init_repo(tmp_path, "repo5")
    _write(repo, "x.txt", "v")
    bus = EventBus()
    seen: list[LogLineEvent] = []

    async def _collect(e: object) -> None:
        if isinstance(e, LogLineEvent) and e.source == "checkpoint":
            seen.append(e)

    bus.subscribe(_collect)
    committer = CheckpointCommitter(repo, bus=bus)
    await committer.commit_milestone("r1", 3)
    assert len(seen) == 1
    assert "checkpoint" in seen[0].message

    # 干净树：无事件
    await committer.commit_milestone("r1", 4)
    assert len(seen) == 1


# 功能：loop 在"写后验证通过"的步骤上触发 committer，写后未验证不触发
# 设计：mock LLM 驱动真实 AgentLoop + 桩 committer——锁定 D3 与 act/verify
#       闭环的接线点（verified_after 语义），与生产装配（runner 注入）解耦
async def test_loop_triggers_committer_on_verified_step() -> None:
    from kama_claude.core.actions.tracker import ActionSemanticsTracker
    from kama_claude.core.context import ExecutionContext
    from kama_claude.core.events.bus import EventBus
    from kama_claude.core.llm.types import LlmResponse, ToolCallBlock
    from kama_claude.core.loop import AgentLoop
    from kama_claude.core.tools.base import BaseTool, ToolResult
    from kama_claude.core.tools.registry import ToolRegistry

    class _Provider:
        def __init__(self, responses: list[LlmResponse]) -> None:
            self._responses = iter(responses)

        async def chat(self, messages, tool_schemas, bus, run_id, *, step=0, system=None):
            return next(self._responses)

    class _Probe(BaseTool):
        description = "probe"
        input_schema: dict[str, object] = {"type": "object", "properties": {}, "required": []}

        def __init__(self, name: str) -> None:
            self.name = name

        async def invoke(self, params):
            return ToolResult(content="ok")

    class _SpyCommitter:
        def __init__(self) -> None:
            self.calls: list[tuple[str, int]] = []

        async def commit_milestone(self, run_id: str, step: int) -> None:
            self.calls.append((run_id, step))

    def _tc(name: str, uid: str, inp: dict[str, object] | None = None) -> ToolCallBlock:
        return ToolCallBlock(id=uid, name=name, input=inp or {})

    registry = ToolRegistry()
    for name in ("write_file", "bash", "read_file"):
        registry.register(_Probe(name))
    spy = _SpyCommitter()
    loop = AgentLoop(
        _Provider([
            LlmResponse(stop_reason="tool_use", tool_calls=[_tc("write_file", "t1")]),
            LlmResponse(stop_reason="tool_use", tool_calls=[_tc("bash", "t2", {"command": "pytest -q"})]),
            LlmResponse(stop_reason="end_turn", text="done"),
        ]),
        registry, EventBus(),
        semantics_tracker=ActionSemanticsTracker(),
        checkpoint_committer=spy,  # type: ignore[arg-type]
    )
    ctx = ExecutionContext(run_id="r1", goal="g", max_steps=5)
    await loop.run(ctx)

    assert ctx.status == "success"
    # 步骤 1 只有写（未验证）不触发；步骤 2 验证成功触发一次
    assert spy.calls == [("r1", 2)]
