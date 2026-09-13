"""
M2 /rewind IPC 契约测试。

职责：锁定 workspace.checkpoints / workspace.rewind 两个 handler 的真实 TCP 契约——
列出 kama checkpoint、reset --hard 回退恢复文件、thread 注入回退说明、
非 checkpoint 目标（任意 sha）被白名单拒绝。
架构位置：测试层；真实 daemon + 临时 git 仓库 workspace，git 缺失时跳过。

覆盖：
- session.create 绑定 workspace 后，workspace.checkpoints 返回预置 checkpoint；
- workspace.rewind 用 checkpoint sha 回退，磁盘文件恢复为 checkpoint 时刻的内容，
  thread 尾部出现 [kama rewind] 说明；
- workspace.rewind 用任意 sha / 用户 commit 被拒绝（rewound=false + error）。
"""

from __future__ import annotations

import asyncio
import shutil
import subprocess
from pathlib import Path

import pytest

from tests.integration.test_d4_config_session_ipc import _send_recv

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="git not available")


# 在临时目录初始化带 user 配置的 git 仓库并预置一个 kama checkpoint
def _make_repo_with_checkpoint(root: Path) -> tuple[Path, str]:
    repo = root / "ws"
    repo.mkdir()
    def git(*args: str) -> str:
        out = subprocess.run(["git", *args], cwd=repo, capture_output=True, text=True, check=True)
        return out.stdout.strip()
    git("init", "-q")
    git("config", "user.email", "test@kama.local")
    git("config", "user.name", "test")
    (repo / "calc.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
    git("add", "-A")
    git("commit", "-q", "-m", "kama: checkpoint run-x 3")
    sha = git("rev-parse", "HEAD")
    return repo, sha


# 功能：checkpoints/rewind 两个 handler 的端到端契约（含白名单拒绝与 thread 说明注入）
# 设计：预置真实 git 仓库 + 真实 daemon TCP 连接，锁「handler ↔ 核心函数 ↔ 磁盘效果」
#       全链路；破坏性 reset --hard 的安全边界（任意 sha 拒绝）必须在 daemon 层验证
async def test_workspace_checkpoints_and_rewind_ipc(
    running_daemon: object,
    free_port: int,
    tmp_path: Path,
) -> None:
    repo, sha = _make_repo_with_checkpoint(tmp_path)
    reader, writer = await asyncio.open_connection("127.0.0.1", free_port)

    # 绑定 workspace 的 chat 会话（与 TUI 同路径）
    resp = await _send_recv(
        reader, writer, "session.create",
        {"mode": "chat", "workspace_path": str(repo)},
        req_id="create",
    )
    sid = resp["result"]["session_id"]

    # checkpoints：返回预置的 kama checkpoint（最新在前）
    resp = await _send_recv(
        reader, writer, "workspace.checkpoints",
        {"session_id": sid, "limit": 20}, req_id="list",
    )
    assert "result" in resp, resp
    checkpoints = resp["result"]["checkpoints"]
    assert len(checkpoints) == 1
    assert checkpoints[0]["sha"] == sha
    assert checkpoints[0]["message"].startswith("kama: checkpoint")

    # 破坏现场，然后 rewind 恢复
    (repo / "calc.py").write_text("def add(a, b):\n    return a - b\n", encoding="utf-8")
    resp = await _send_recv(
        reader, writer, "workspace.rewind",
        {"session_id": sid, "sha": sha}, req_id="rewind",
    )
    assert resp["result"]["rewound"] is True, resp
    assert resp["result"]["short"] == sha[:7]
    assert (repo / "calc.py").read_text(encoding="utf-8") == "def add(a, b):\n    return a + b\n"

    # thread 尾部注入 [kama rewind] 说明
    resp = await _send_recv(
        reader, writer, "session.get_history", {"session_id": sid}, req_id="hist",
    )
    tail = resp["result"]["messages"][-1]
    assert tail["role"] == "user"
    assert "[kama rewind]" in str(tail["content"])

    # 白名单拒绝：用户 commit 与任意 sha 都不能作为回退目标
    (repo / "calc.py").write_text("def add(a, b):\n    return 0\n", encoding="utf-8")
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "user commit"], cwd=repo, check=True)
    user_sha = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=repo, capture_output=True, text=True, check=True
    ).stdout.strip()
    for bad_sha in (user_sha, "deadbeef"):
        resp = await _send_recv(
            reader, writer, "workspace.rewind",
            {"session_id": sid, "sha": bad_sha}, req_id="bad",
        )
        assert resp["result"]["rewound"] is False, resp
        assert resp["result"]["error"] != ""

    writer.close()
    await writer.wait_closed()
