"""CLI agent.run 权限 profile 适配测试。"""

from __future__ import annotations

import asyncio
import importlib
import io
import subprocess
import sys
from pathlib import Path
from typing import Any

from kama_claude.core.config import KamaConfig

run_cli = importlib.import_module("kama_claude.cli.commands.run")
cli_main = importlib.import_module("kama_claude.cli.main")


# 功能：验证 CLI 在真实重定向管道中输出的中文仍按 UTF-8 编码
# 设计：子进程使用 PIPE 捕获原始 bytes，再严格 UTF-8 解码，直接覆盖 Windows capture 边界
def test_cli_subprocess_outputs_utf8_chinese() -> None:
    script = (
        "import asyncio\n"
        "from kama_claude.cli.main import _configure_cli_stdio\n"
        "from kama_claude.cli.commands.run import StdoutPrinter\n"
        "_configure_cli_stdio()\n"
        "asyncio.run(StdoutPrinter().handle({'type': 'llm.token', 'token': '中文测试'}))\n"
    )
    completed = subprocess.run(
        [sys.executable, "-c", script],
        cwd=Path(__file__).parents[2],
        capture_output=True,
        check=False,
    )

    assert completed.returncode == 0, completed.stderr.decode("utf-8")
    assert completed.stdout.decode("utf-8") == "中文测试"


# 功能：验证 CLI 在同一重定向边界下保留中英文与 Unicode 混合文本
# 设计：使用 StdoutPrinter 的真实 token 输出，避免只测试独立编码函数而漏掉 renderer 路径
def test_cli_subprocess_outputs_mixed_unicode() -> None:
    script = (
        "import asyncio\n"
        "from kama_claude.cli.main import _configure_cli_stdio\n"
        "from kama_claude.cli.commands.run import StdoutPrinter\n"
        "_configure_cli_stdio()\n"
        "asyncio.run(StdoutPrinter().handle({'type': 'llm.token', 'token': '中文 English 🌙'}))\n"
    )
    completed = subprocess.run(
        [sys.executable, "-c", script],
        cwd=Path(__file__).parents[2],
        capture_output=True,
        check=False,
    )

    assert completed.returncode == 0, completed.stderr.decode("utf-8")
    assert completed.stdout.decode("utf-8") == "中文 English 🌙"


# 功能：验证 CLI 初始化不会要求 StringIO 提供 reconfigure 或底层 buffer
# 设计：替换 stdout/stderr 为最小文本流，覆盖 pytest capture 与嵌入调用的兼容边界
def test_cli_stdio_configuration_accepts_stringio(monkeypatch) -> None:
    stdout = io.StringIO()
    stderr = io.StringIO()
    monkeypatch.setattr(sys, "stdout", stdout)
    monkeypatch.setattr(sys, "stderr", stderr)

    cli_main._configure_cli_stdio()

    stdout.write("中文测试")
    stderr.write("中文错误")
    assert stdout.getvalue() == "中文测试"
    assert stderr.getvalue() == "中文错误"


async def test_stdout_printer_keeps_tool_status_ascii(capsys) -> None:
    """工具状态符号在 Windows 默认 GBK 输出下不得触发编码异常。"""
    printer = run_cli.StdoutPrinter()

    await printer.handle(
        {"type": "tool.call_finished", "tool_name": "bash", "elapsed_ms": 1}
    )
    await printer.handle(
        {
            "type": "tool.call_failed",
            "tool_name": "bash",
            "error_message": "failed",
        }
    )

    output = capsys.readouterr()
    assert "[tool] bash OK  1ms" in output.out
    assert "[tool] bash ERROR  failed" in output.err


class _FakeSocketClient:
    """记录 agent.run payload，并可注入 Local RTA 不变量违规事件。"""

    def __init__(self, host: str, port: int, *, emit_permission_request: bool = False) -> None:
        self.handler = None
        self.commands: list[tuple[str, dict[str, Any]]] = []
        self._emit_permission_request = emit_permission_request

    async def connect(self) -> None:
        return None

    def on_event(self, handler) -> None:
        self.handler = handler

    async def run_event_loop(self) -> None:
        await asyncio.Event().wait()

    async def send_command(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        self.commands.append((method, params))
        if method == "agent.run":
            asyncio.create_task(self._emit_run_events())
        return {}

    async def close(self) -> None:
        return None

    async def _emit_run_events(self) -> None:
        assert self.handler is not None
        if self._emit_permission_request:
            await self.handler(
                {
                    "type": "permission.requested",
                    "tool_use_id": "tool-1",
                    "tool_name": "bash",
                    "params": {"command": "echo ok"},
                }
            )
        await self.handler({"type": "run.finished", "status": "success"})


class _EarlyExitSocketClient:
    """模拟 server 在 run.finished 前关闭事件流的客户端。"""

    termination_reason = "eof"
    termination_exception = None
    event_count = 0
    last_event_type = None
    last_run_id = None

    def __init__(self, host: str, port: int) -> None:
        self.commands: list[tuple[str, dict[str, Any]]] = []

    async def connect(self) -> None:
        return None

    def on_event(self, handler) -> None:
        return None

    async def run_event_loop(self) -> None:
        return None

    async def send_command(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        self.commands.append((method, params))
        return {}

    async def close(self) -> None:
        return None


def _client_factory_for(
    clients: list[_FakeSocketClient], *, emit_permission_request: bool = False
):
    """返回测试用 SocketClient 工厂，保持 CLI 的真实注入边界。"""

    def _factory(host: str, port: int) -> _FakeSocketClient:
        client = _FakeSocketClient(
            host, port, emit_permission_request=emit_permission_request
        )
        clients.append(client)
        return client

    return _factory


async def test_default_run_sends_interactive_ask_profile(monkeypatch, tmp_path) -> None:
    """普通 kama run 显式携带 ASK + INTERACTIVE，且不发送 permission.respond。"""
    monkeypatch.chdir(tmp_path)
    clients: list[_FakeSocketClient] = []
    monkeypatch.setattr(run_cli, "SocketClient", _client_factory_for(clients))

    result = await run_cli._run_async("smoke", KamaConfig())

    assert result == 0
    agent_payload = next(params for method, params in clients[0].commands if method == "agent.run")
    assert agent_payload["permission_mode"] == "ask"
    assert agent_payload["permission_interaction"] == "interactive"
    assert not any(method == "permission.respond" for method, _ in clients[0].commands)


async def test_local_rta_sends_unattended_full_access_profile(monkeypatch, tmp_path) -> None:
    """Local RTA 只把两轴 profile 交给 Core，不再注册自动 responder。"""
    monkeypatch.chdir(tmp_path)
    clients: list[_FakeSocketClient] = []
    monkeypatch.setattr(run_cli, "SocketClient", _client_factory_for(clients))

    result = await run_cli._run_async("smoke", KamaConfig(), local_rta_permissions=True)

    assert result == 0
    agent_payload = next(params for method, params in clients[0].commands if method == "agent.run")
    assert agent_payload["permission_mode"] == "full_access"
    assert agent_payload["permission_interaction"] == "unattended"
    assert not any(method == "permission.respond" for method, _ in clients[0].commands)


async def test_local_rta_permission_event_is_invariant_failure(
    monkeypatch, tmp_path, capsys
) -> None:
    """Local RTA 收到 permission.requested 时失败退出，绝不补发 allow_once。"""
    monkeypatch.chdir(tmp_path)
    clients: list[_FakeSocketClient] = []
    monkeypatch.setattr(
        run_cli,
        "SocketClient",
        _client_factory_for(clients, emit_permission_request=True),
    )

    result = await run_cli._run_async("smoke", KamaConfig(), local_rta_permissions=True)

    assert result == 1
    assert not any(method == "permission.respond" for method, _ in clients[0].commands)
    assert "unattended permission invariant violated" in capsys.readouterr().err


async def test_default_run_keeps_external_approval_behavior(monkeypatch, tmp_path, capsys) -> None:
    """普通 kama run 仍展示 pending，并等待外部 permission.respond。"""
    monkeypatch.chdir(tmp_path)
    clients: list[_FakeSocketClient] = []
    monkeypatch.setattr(
        run_cli,
        "SocketClient",
        _client_factory_for(clients, emit_permission_request=True),
    )

    result = await run_cli._run_async("smoke", KamaConfig())

    assert result == 0
    assert not any(method == "permission.respond" for method, _ in clients[0].commands)
    assert "waiting for an explicit permission.respond" in capsys.readouterr().out


async def test_run_fails_fast_when_event_reader_ends_before_finished(monkeypatch, tmp_path, capsys) -> None:
    """reader 在终态前结束时，CLI 立即失败而不是永久等待。"""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(run_cli, "SocketClient", _EarlyExitSocketClient)

    result = await run_cli._run_async("smoke", KamaConfig())

    assert result == 1
    assert "event stream terminated before run.finished" in capsys.readouterr().err
