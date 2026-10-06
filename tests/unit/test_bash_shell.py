"""
bash 工具 shell 解析与输出解码的单元测试。

背景（2026-09-10 会话事故）：模型按工具名 "bash" 发 POSIX 命令（tail / heredoc / $(( ))），
但 Windows 上 create_subprocess_shell 实际是 cmd.exe，命令全部失败；
且 cmd 的 GBK 输出被按 UTF-8 解码成乱码，模型无法自我纠正。

解码策略的关键教训：短 GBK 串往往恰好是合法 UTF-8，会静默解成另一种乱码，
所以「先试 UTF-8」不成立 —— 首选编码必须由实际使用的 shell 决定。
"""

from __future__ import annotations

import asyncio
import sys
import time
from pathlib import Path

import pytest
from evals.kama_eval.execution_diagnostics import append_phase_record

import kama_claude.core.tools.builtin.bash as bash_mod
from kama_claude.core.tools.builtin.bash import BashTool, _decode_output, _resolve_bash

# ---------- 1. 输出解码 ----------


def test_decode_output_utf8_passthrough() -> None:
    # bash 分支：UTF-8 优先
    assert _decode_output(b"hello workspace", prefer_local=False) == (
        "hello workspace"
    )
    assert _decode_output("中文输出".encode(), prefer_local=False) == "中文输出"


def test_decode_output_gbk_not_mojibake() -> None:
    # cmd 分支（真实事故原文）：GBK 输出按本地编码优先解码
    raw = "系统找不到指定的路径。\r\n'tail' 不是内部或外部命令\r\n".encode("gbk")
    decoded = _decode_output(raw, prefer_local=True)
    assert "系统找不到指定的路径" in decoded
    assert "tail" in decoded


def test_decode_output_mojibake_regression() -> None:
    # 教训用例：旧行为 decode("utf-8", errors="replace") 把 GBK 解成乱码，模型无法读；
    # 新策略（cmd 分支本地编码优先）能完整还原
    raw = "系统找不到指定的路径".encode("gbk")
    old_style = raw.decode("utf-8", errors="replace")
    assert "系统" not in old_style  # 旧行为确实是乱码
    assert "系统" in _decode_output(raw, prefer_local=True)


def test_decode_output_fallback_chain() -> None:
    # 两种编码都解不通的非法字节 → 保底替换而非抛异常
    decoded = _decode_output(b"\xff\xfe\x81\x40", prefer_local=False)
    assert isinstance(decoded, str) and decoded


# ---------- 2. bash 解析 ----------


# 功能：解析结果不得落到 System32 或 WindowsApps 的系统 shell 别名
# 设计：直接检查解析后的绝对路径，覆盖 WindowsApps 别名绕过旧 System32 防护的回归
def test_resolve_bash_never_returns_system_alias() -> None:
    resolved = _resolve_bash()
    if resolved is not None:
        path = str(resolved).lower()
        assert "system32" not in path
        assert "windowsapps" not in path


# ---------- 3. shell 语义分支（需要真实 bash） ----------

_has_bash = _resolve_bash() is not None


@pytest.mark.skipif(not _has_bash, reason="no real bash on this machine")
async def test_bash_tool_runs_posix_syntax(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "marker.txt").write_text("ws-ok", encoding="utf-8")

    tool = BashTool(ws)
    assert tool._bash is not None  # 分支前提

    # 事故原型的 POSIX 语法：算术展开、管道 + tail、相对路径读 workspace 文件
    result = await tool.invoke({"command": "echo $((6*7))", "timeout": 30})
    assert result.is_error is False
    assert "42" in result.content and "$((" not in result.content

    result = await tool.invoke({"command": "printf 'a\\nb\\nc\\n' | tail -1", "timeout": 30})
    assert result.is_error is False
    assert result.content.strip() == "c"

    result = await tool.invoke({"command": "cat marker.txt", "timeout": 30})
    assert result.is_error is False
    assert "ws-ok" in result.content  # cwd 绑定在 bash 分支下依然生效

    result = await tool.invoke({"command": "cat <<'EOF'\nheredoc-ok\nEOF", "timeout": 30})
    assert result.is_error is False
    assert "heredoc-ok" in result.content


# 功能：验证 Bash 的 pipefail 保留 tail/head 前级命令的非零退出状态
# 设计：上游 Python 故意退出 7，末级过滤器仍成功；工具结果必须继续暴露 7
@pytest.mark.skipif(not _has_bash, reason="no real bash on this machine")
async def test_bash_pipeline_propagates_upstream_failure() -> None:
    tool = BashTool()
    executable = Path(sys.executable).as_posix()
    for sink in ("tail -n 1", "head -n 1"):
        result = await tool.invoke(
            {
                "command": f'"{executable}" -c \'import sys; sys.exit(7)\' | {sink}',
                "timeout": 30,
            }
        )
        assert result.is_error is True
        assert result.exit_code == 7


# 功能：验证 Bash 失败前留下的真实文件变化进入 ToolResult
# 设计：不分析命令文本，只比较绑定工作区的调用前后文件状态
@pytest.mark.skipif(not _has_bash, reason="no real bash on this machine")
async def test_bash_partial_write_is_reported_on_nonzero_exit(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    result = await BashTool(workspace).invoke(
        {"command": "printf partial > created.txt; exit 7", "timeout": 30}
    )
    assert result.is_error is True
    assert result.exit_code == 7
    assert result.workspace_changes == ["created.txt"]


# 功能：验证 Bash 只读期间并发写入 control_dir 诊断不会变成工作区改动。
# 设计：让真实 Bash 调用跨过外部 append 时段，断言其前后快照仍为空而控制文件确实落盘。
@pytest.mark.skipif(not _has_bash, reason="no real bash on this machine")
async def test_bash_read_only_ignores_concurrent_control_diagnostics(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "stable.py").write_text("VALUE = 1\n", encoding="utf-8")
    control_dir = tmp_path / "control"
    control_dir.mkdir()
    diagnostics_path = control_dir / ".eval_execution_diagnostics.jsonl"

    bash_task = asyncio.create_task(
        BashTool(workspace).invoke({"command": "sleep 0.2; cat stable.py", "timeout": 5})
    )
    await asyncio.sleep(0.05)
    started = time.monotonic()
    await asyncio.to_thread(
        append_phase_record,
        diagnostics_path,
        phase="provider",
        outcome="COMPLETED",
        started=started,
        ended=time.monotonic(),
        clock_domain="parent",
    )
    result = await bash_task

    assert result.is_error is False
    assert result.workspace_changes == []
    assert diagnostics_path.is_file()
    assert not (workspace / diagnostics_path.name).exists()


# 功能：验证 shell 回退仍以系统原生方式执行命令
# 设计：pipefail 是真实 Bash 选项，不应拼接到 cmd.exe 或 /bin/sh 命令前
async def test_fallback_shell_receives_unmodified_command(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict[str, object] = {}

    async def fake_shell(command: str, **kwargs: object) -> _FakeProc:
        captured["command"] = command
        return _FakeProc()

    monkeypatch.setattr(bash_mod, "_resolve_bash", lambda: None)
    monkeypatch.setattr(bash_mod.asyncio, "create_subprocess_shell", fake_shell)
    result = await BashTool().invoke({"command": "printf native-shell", "timeout": 10})
    assert result.is_error is False
    assert captured["command"] == "printf native-shell"


@pytest.mark.skipif(not _has_bash, reason="no real bash on this machine")
async def test_bash_branch_forces_python_utf8_output() -> None:
    # PYTHONUTF8=1 传播到 python 子进程：管道下 stdout 编码应为 utf-8（否则中文 Windows 是 cp936）
    tool = BashTool()
    cmd = (
        f'"{Path(sys.executable).as_posix()}" '
        '-c "import sys; print(sys.stdout.encoding)"'
    )
    result = await tool.invoke({"command": cmd, "timeout": 30})
    assert result.is_error is False
    assert "utf-8" in result.content.lower()


@pytest.mark.skipif(sys.platform != "win32", reason="fallback shell on win32 is cmd.exe")
async def test_cmd_fallback_branch_is_reachable_and_distinct(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # 强制走旧路径（找不到 bash → create_subprocess_shell = cmd.exe），
    # 证明两个分支行为确实不同（这就是事故的根因）
    monkeypatch.setattr(bash_mod, "_resolve_bash", lambda: None)

    tool = bash_mod.BashTool()
    assert tool._bash is None

    result = await tool.invoke({"command": "echo $((6*7))", "timeout": 30})
    assert result.is_error is False
    # cmd 不做算术展开：字面量原样输出（bash 分支下是 42）
    assert "$((6*7))" in result.content


async def test_unresolved_bash_keeps_workspace_semantics(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # 设计不变量：cmd 回退分支同样尊重 workspace 绑定
    monkeypatch.setattr(bash_mod, "_resolve_bash", lambda: None)
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "legacy.txt").write_text("cwd-ok", encoding="utf-8")

    tool = bash_mod.BashTool(ws)
    result = await tool.invoke({"command": "type legacy.txt", "timeout": 30})
    assert result.is_error is False
    assert "cwd-ok" in result.content


# ---------- 4. 不闪窗：子进程必须带 CREATE_NO_WINDOW ----------


class _FakeProc:
    returncode = 0

    async def communicate(self) -> tuple[bytes, None]:
        return (b"ok", None)

    def kill(self) -> None:
        pass


async def test_child_processes_get_create_no_window(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """daemon 无控制台（CREATE_NO_WINDOW | DETACHED_PROCESS 启动），
    子进程若不带 CREATE_NO_WINDOW，Windows 会为 bash/cmd 新开一个可见窗口。"""
    import subprocess

    captured: dict[str, object] = {}

    async def fake_exec(*args: object, **kwargs: object) -> _FakeProc:
        captured["flags"] = kwargs.get("creationflags")
        return _FakeProc()

    async def fake_shell(*args: object, **kwargs: object) -> _FakeProc:
        captured["flags"] = kwargs.get("creationflags")
        return _FakeProc()

    # bash 分支
    if _resolve_bash() is not None:
        monkeypatch.setattr(bash_mod.asyncio, "create_subprocess_exec", fake_exec)
        result = await BashTool().invoke({"command": "echo hi", "timeout": 10})
        assert "ok" in result.content
    # cmd 回退分支
    monkeypatch.setattr(bash_mod, "_resolve_bash", lambda: None)
    monkeypatch.setattr(bash_mod.asyncio, "create_subprocess_shell", fake_shell)
    result = await BashTool().invoke({"command": "echo hi", "timeout": 10})
    assert "ok" in result.content

    if sys.platform == "win32":
        assert captured["flags"] == subprocess.CREATE_NO_WINDOW
    else:
        assert captured["flags"] == 0
