"""
bash 工具 shell 解析与输出解码的单元测试。

背景（2026-09-10 会话事故）：模型按工具名 "bash" 发 POSIX 命令（tail / heredoc / $(( ))），
但 Windows 上 create_subprocess_shell 实际是 cmd.exe，命令全部失败；
且 cmd 的 GBK 输出被按 UTF-8 解码成乱码，模型无法自我纠正。

解码策略的关键教训：短 GBK 串往往恰好是合法 UTF-8，会静默解成另一种乱码，
所以「先试 UTF-8」不成立 —— 首选编码必须由实际使用的 shell 决定。
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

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
