from __future__ import annotations

import asyncio
import json
import sys
import time
from pathlib import Path

import pytest

from nanobot.agent.tools.cli_apps import CliAppsTool
from nanobot.agent.tools.context import RequestContext, request_context
from nanobot.agent.tools.exec_session import ExecSessionManager
from nanobot.agent.tools.registry import is_tool_error_result
from nanobot.apps.cli.service import CliAppManager, CliAppsRuntimeConfig


def _write_cache(path: Path, registry: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps({"_cached_at": time.time(), "data": registry}),
        encoding="utf-8",
    )


@pytest.fixture
def installed_cli(
    tmp_path: Path,
    monkeypatch,
) -> tuple[CliAppsTool, ExecSessionManager]:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    data_dir = tmp_path / "data"
    registry = {
        "meta": {"updated": "2026-04-16"},
        "clis": [
            {
                "name": "gimp",
                "display_name": "GIMP",
                "version": "1.0.0",
                "description": "Image editing",
                "category": "image",
                "install_cmd": "pip install cli-anything-gimp",
                "entry_point": "cli-anything-gimp",
            }
        ],
    }
    _write_cache(data_dir / "harness_registry_cache.json", registry)
    _write_cache(data_dir / "public_registry_cache.json", {"meta": {}, "clis": []})
    _write_cache(data_dir / "extensions_registry_cache.json", {"meta": {}, "clis": []})
    CliAppManager(workspace=workspace, data_dir=data_dir)._save_installed(
        {"gimp": {"entry_point": sys.executable}}
    )
    monkeypatch.setattr("nanobot.apps.cli.service.get_runtime_subdir", lambda _name: data_dir)

    sessions = ExecSessionManager()
    return CliAppsTool(
        workspace=workspace,
        restrict_to_workspace=True,
        runtime=CliAppsRuntimeConfig(run_timeout=5),
        sessions=sessions,
    ), sessions


@pytest.mark.asyncio
async def test_run_cli_app_uses_installed_registry_app(installed_cli) -> None:
    tool, _ = installed_cli
    # 用 Python 作为测试应用；在参数尾部验证 shell 元字符仍是一个原样参数。
    argument = "a & b"
    assert tool.name == "run_cli_app"
    result = await tool.execute(name="gimp", args=["-c", "import sys; print(sys.argv[1])", argument])
    assert not is_tool_error_result(result)
    assert "Exit code: 0" in result and argument in result.splitlines()


@pytest.mark.asyncio
async def test_installed_cli_runs_without_catalog(installed_cli, monkeypatch) -> None:
    """即使目录查询失败，已安装入口仍能按名称执行。"""
    tool, _ = installed_cli

    def offline(*_args, **_kwargs):
        pytest.fail("运行已安装应用不应读取目录")

    monkeypatch.setattr(CliAppManager, "get_app", offline)
    result = await tool.execute("GIMP", ["-c", "print('offline-ok')"])
    assert not is_tool_error_result(result)
    assert "offline-ok" in result.splitlines()


@pytest.mark.asyncio
@pytest.mark.parametrize(("script", "message"), [
    ("import sys; print('应用失败', file=sys.stderr); sys.exit(3)", "Exit code: 3"),
    ("import time; time.sleep(5)", "Reason: max_runtime"),
    ("import sys; print('head' + 'x' * 13000 + 'tail'); sys.exit(7)", "Exit code: 7"),
])
async def test_cli_app_reports_failure(installed_cli, script: str, message: str) -> None:
    tool, _ = installed_cli
    result = await tool.execute(name="gimp", args=["-X", "utf8", "-c", script], timeout=1)
    assert is_tool_error_result(result)
    assert message in result
    if message == "Exit code: 3":
        assert "应用失败" in result
    if message == "Exit code: 7":
        assert "chars truncated from output" in result
        assert result.index(message) < result.index("headxxxx")
        assert "xxtail" in result


@pytest.mark.asyncio
async def test_cli_app_can_be_stopped_by_its_session_while_running(installed_cli) -> None:
    tool, sessions = installed_cli
    ready = tool.workspace / "started"
    script = "from pathlib import Path; import time; Path('started').touch(); time.sleep(20)"
    with request_context(RequestContext(
        channel="webui", chat_id="cli-test", workspace=tool.workspace, session_key="webui:cli-test",
    )):
        execution = asyncio.create_task(tool.execute("gimp", ["-c", script], timeout=10))
    try:
        async with asyncio.timeout(5):
            while not ready.exists():
                await asyncio.sleep(0.02)
            assert not execution.done(), "网关必须能在 CLI 退出之前处理停止请求"
            assert await sessions.terminate_by_owner("webui:cli-test") == 1
        result = await execution
        assert is_tool_error_result(result)
        assert "Session terminated" in result
        assert not sessions.has_pending_work
    finally:
        await sessions.close_all()
        await asyncio.gather(execution, return_exceptions=True)


def test_run_cli_app_rejects_uninstalled_app(tmp_path: Path, monkeypatch) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    data_dir = tmp_path / "data"
    registry = {
        "meta": {"updated": "2026-04-16"},
        "clis": [
            {
                "name": "gimp",
                "display_name": "GIMP",
                "version": "1.0.0",
                "description": "Image editing",
                "category": "image",
                "install_cmd": "pip install cli-anything-gimp",
                "entry_point": "cli-anything-gimp",
            }
        ],
    }
    _write_cache(data_dir / "harness_registry_cache.json", registry)
    _write_cache(data_dir / "public_registry_cache.json", {"meta": {}, "clis": []})
    _write_cache(data_dir / "extensions_registry_cache.json", {"meta": {}, "clis": []})
    monkeypatch.setattr("nanobot.apps.cli.service.get_runtime_subdir", lambda _name: data_dir)
    tool = CliAppsTool(workspace=workspace, restrict_to_workspace=True)

    result = asyncio.run(tool.execute(name="gimp"))

    assert "not installed" in result


def test_run_cli_app_description_names_only_settings_installed_apps(tmp_path: Path, monkeypatch) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    data_dir = tmp_path / "data"
    CliAppManager(workspace=workspace, data_dir=data_dir)._save_installed(
        {"drawio": {"entry_point": "cli-anything-drawio"}}
    )
    monkeypatch.setattr("nanobot.apps.cli.service.get_runtime_subdir", lambda _name: data_dir)

    tool = CliAppsTool(workspace=workspace)

    assert "Settings CLI Apps: drawio" in tool.description
    assert "ordinary system CLIs such as git, gh" in tool.description


def test_cli_app_tool_provides_context_only_for_attachment(tmp_path: Path) -> None:
    tool = CliAppsTool(workspace=tmp_path)
    provider = tool.runtime_context_provider()
    assert provider is not None

    empty = asyncio.run(provider(RequestContext(
        channel="websocket",
        chat_id="chat",
        original_user_text="hello",
        workspace=tmp_path,
    )))
    attached = asyncio.run(provider(RequestContext(
        channel="websocket",
        chat_id="chat",
        original_user_text="use @drawio",
        metadata={
            "cli_apps": [{
                "name": "drawio",
                "entry_point": "cli-anything-drawio",
            }],
        },
        workspace=tmp_path,
    )))

    assert empty is None
    assert attached is not None
    assert attached.source == "cli_apps"
    assert "CLI App Attachment: @drawio" in attached.content
