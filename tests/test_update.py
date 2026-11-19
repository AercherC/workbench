from __future__ import annotations

import subprocess
import sys
from unittest.mock import Mock

import pytest
import typer
from typer.testing import CliRunner

from nanobot import update
from nanobot.cli.update import update as update_command
from nanobot.optional_features import install_packages


@pytest.mark.parametrize("args", [[], ["--check"]])
def test_cli_does_not_use_an_online_update_source(args):
    app = typer.Typer()
    app.command()(update_command)
    result = CliRunner().invoke(app, args)
    assert result.exit_code != 0
    assert "Online updates are unavailable" in result.output


def test_source_rebuild_uses_only_the_local_checkout(tmp_path, monkeypatch):
    monkeypatch.setattr(update, "source_checkout", lambda: tmp_path)
    assert update._prepare_source() == tmp_path
    monkeypatch.setattr(update, "source_checkout", lambda: None)
    with pytest.raises(update.UpdateError, match="source checkout"):
        update._prepare_source()


@pytest.mark.parametrize("has_uv", [False, True])
def test_installer_bootstraps_only_when_pip_is_missing(monkeypatch, has_uv):
    calls = []

    def run(command, **kwargs):
        calls.append(command)
        if len(calls) == 1:
            return subprocess.CompletedProcess(command, 1, "", "No module named pip")
        return subprocess.CompletedProcess(command, 0, "", "")

    monkeypatch.setattr("nanobot.optional_features.shutil.which", lambda _: "uv" if has_uv else None)
    result = install_packages(["--force-reinstall", "--no-deps", "nanobot-ai==0.3.5"], "update", runner=run)
    assert result.ok
    if has_uv:
        assert calls[1][:5] == ["uv", "pip", "install", "--python", sys.executable]
        assert "--reinstall" in calls[1]
        assert "--force-reinstall" not in calls[1]
        assert "--no-deps" in calls[1]
    else:
        assert calls[1] == [sys.executable, "-m", "ensurepip", "--upgrade"]
        assert calls[2] == calls[0]



def test_installer_preserves_satisfied_dependencies():
    runner = Mock(return_value=subprocess.CompletedProcess([], 0, "", ""))
    assert install_packages(["nanobot-ai==0.3.5"], "update", upgrade=True, runner=runner).ok
    command = runner.call_args.args[0]
    assert command[:4] == [sys.executable, "-m", "pip", "install"]
    assert command[command.index("--upgrade-strategy") + 1] == "only-if-needed"
    assert "--force-reinstall" not in command



def test_windows_launchers_are_replaced_without_overwriting_running_file(monkeypatch, tmp_path):
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(update.sysconfig, "get_path", lambda _: str(tmp_path))
    launcher = tmp_path / "nanobot.exe"
    launcher.write_bytes(b"old")
    with update._release_windows_launchers():
        assert not launcher.exists()
        assert (tmp_path / ".nanobot.exe.update-backup").read_bytes() == b"old"
        launcher.write_bytes(b"new")
    assert launcher.read_bytes() == b"new"
    assert not (tmp_path / ".nanobot.exe.update-backup").exists()



def test_windows_launchers_are_restored_after_failed_or_noop_install(monkeypatch, tmp_path):
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(update.sysconfig, "get_path", lambda _: str(tmp_path))
    launcher = tmp_path / "nanobot.exe"
    launcher.write_bytes(b"old")
    with pytest.raises(update.UpdateError):
        with update._release_windows_launchers():
            raise update.UpdateError("offline")
    assert launcher.read_bytes() == b"old"



def test_windows_recovers_launcher_left_by_interrupted_update(monkeypatch, tmp_path):
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(update.sysconfig, "get_path", lambda _: str(tmp_path))
    (tmp_path / ".nanobot.exe.update-backup").write_bytes(b"old")
    with update._release_windows_launchers():
        pass
    assert (tmp_path / "nanobot.exe").read_bytes() == b"old"



@pytest.mark.parametrize("flag", ["--dev", "--update-dev"])
def test_cli_dev_is_explicit(monkeypatch, flag):
    install = Mock(return_value={"version": "0.3.5", "requires_restart": True})
    monkeypatch.setattr(update, "update_installation", install)
    app = typer.Typer()
    app.command()(update_command)
    assert CliRunner().invoke(app, [flag]).exit_code == 0
    assert install.call_args.kwargs["dev"] is True



@pytest.mark.parametrize("receipt,command", [
    ("uv-receipt.toml", "uv tool"),
    ("pipx_metadata.json", "pipx"),
])
def test_tool_manager_environment_is_not_overwritten(tmp_path, monkeypatch, receipt, command):
    (tmp_path / receipt).write_text("owned by installer", encoding="utf-8")
    monkeypatch.setattr(sys, "prefix", str(tmp_path))
    assert command in update.update_blocked_reason()
