"""在当前 Python 环境中重建本地源码安装。"""

from __future__ import annotations

import importlib
import json
import os
import subprocess
import sys
import sysconfig
import tomllib
from collections.abc import Callable, Generator
from contextlib import contextmanager, suppress
from importlib.metadata import MetadataPathFinder
from pathlib import Path
from typing import TypedDict

from nanobot.bun import bun_environment, ensure_bun
from nanobot.installation_lock import (
    InstallationBusyError,
    installation_access,
    pending_update_path,
)


class UpdateError(RuntimeError):
    """An update cannot proceed or did not finish successfully."""

    def __init__(self, message: str, *, needs_repair: bool = False) -> None:
        super().__init__(message)
        self.needs_repair = needs_repair


class UpdateResult(TypedDict):
    version: str
    source: str
    requires_restart: bool


def _run(
    command: list[str], *, cwd: Path | None = None, env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    try:
        result = subprocess.run(
            command, cwd=cwd, env=env, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=900,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise UpdateError(f"Could not run {Path(command[0]).name}: {exc}") from exc
    return result


def _checked(command: list[str], *, cwd: Path | None = None) -> str:
    result = _run(command, cwd=cwd)
    if result.returncode:
        raise UpdateError((result.stderr or result.stdout).strip()[-4000:])
    return result.stdout.strip()


def source_checkout() -> Path | None:
    root = Path(__file__).resolve().parent.parent
    if (root / "pyproject.toml").is_file() and (root / "tui/package.json").is_file():
        return root
    return None


def update_blocked_reason() -> str:
    """Do not replace files owned by another deployment or package manager."""
    if Path("/.dockerenv").exists() or os.environ.get("RENDER") == "true":
        return "This installation is deployed in a container. Rebuild and redeploy its image."
    prefix = Path(sys.prefix)
    if (prefix / "uv-receipt.toml").exists():
        return "Rebuild from a local source checkout outside the uv tool environment."
    if (prefix / "pipx_metadata.json").exists():
        return "Rebuild from a local source checkout outside the pipx tool environment."
    if sys.prefix == sys.base_prefix:
        return "Use the installer or package manager that owns this Python installation. In-app updates require a virtual environment."
    return ""


def incomplete_update() -> bool:
    """A marker survives failure or process termination after mutation begins."""
    return pending_update_path().exists()


def _mark_installing() -> None:
    path = pending_update_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as marker:
        marker.write("Installation may be incomplete. Stop nanobot and retry the update.\n")
        marker.flush()
        os.fsync(marker.fileno())


def _verify_installation(expected: str, source: str) -> None:
    # Match normal `python -m nanobot` restart resolution as well as isolated
    # installed-package resolution. A version from dist-info alone can hide a
    # checkout shadowing the installed wheel through cwd or PYTHONPATH.
    probe = (
        "import json, nanobot; from pathlib import Path; "
        "print(json.dumps([nanobot.__version__, str(Path(nanobot.__file__).resolve())]))"
    )
    installed = json.loads(_checked([sys.executable, "-I", "-c", probe]))
    restarted = json.loads(_checked([sys.executable, "-c", probe]))
    if installed[0] != expected:
        raise UpdateError(f"Installed version is {installed[0]}, expected {expected}. Check the installation environment.")
    if installed != restarted:
        raise UpdateError(
            "The restart would load a different nanobot package. Stop nanobot and restart "
            "outside the source checkout, without a source directory in PYTHONPATH."
        )
    if Path(installed[1]).parent != Path(source) / "nanobot":
        raise UpdateError("The interpreter does not load the updated source checkout. Check the editable installation.")


def _prepare_source() -> Path:
    """仅重建当前已签出的源码，由操作者选择更新来源。"""
    root = source_checkout()
    if root is None:
        raise UpdateError("Open a Workbench source checkout before rebuilding it.")
    return root


def _install(arguments: list[str]) -> None:
    from nanobot.optional_features import install_packages

    with _release_windows_launchers():
        result = install_packages(arguments, "nanobot update", runner=_run)
        if not result.ok:
            raise UpdateError(f"Package installation failed: {result.output[-4000:]}")


@contextmanager
def _release_windows_launchers() -> Generator[None]:
    """Windows permits renaming running launchers, but pip cannot overwrite them."""
    moved: list[tuple[Path, Path]] = []
    try:
        if sys.platform == "win32":
            import gc

            # Metadata discovery can keep the launcher's embedded ZIP open on Windows.
            importlib.invalidate_caches()
            MetadataPathFinder().invalidate_caches()
            gc.collect()
            scripts = Path(sysconfig.get_path("scripts"))
            for name in ("nanobot.exe", "nanobot-desktop-tui.exe"):
                launcher = scripts / name
                backup = scripts / f".{name}.update-backup"
                try:
                    if backup.is_file() and not launcher.exists():
                        backup.rename(launcher)
                    else:
                        backup.unlink(missing_ok=True)
                except PermissionError as exc:
                    raise UpdateError("Restart running nanobot processes before updating again.") from exc
                if launcher.is_file():
                    try:
                        launcher.rename(backup)
                    except PermissionError as exc:
                        raise UpdateError(
                            "Stop other nanobot processes and retry with `python -m nanobot update --dev`."
                        ) from exc
                    moved.append((launcher, backup))
        yield
    finally:
        for launcher, backup in reversed(moved):
            if not launcher.exists():
                backup.rename(launcher)
            else:
                # An old gateway/console may still hold this file; the next update cleans it.
                with suppress(PermissionError):
                    backup.unlink(missing_ok=True)


def update_installation(
    *, dev: bool = False, output: Callable[[str], None] = print,
) -> UpdateResult:
    """Update application files and verify their version in a fresh interpreter."""
    if not dev:
        raise UpdateError("Online updates are unavailable. Use the local source checkout to rebuild.")
    reason = update_blocked_reason()
    if reason:
        raise UpdateError(reason)
    try:
        with installation_access(updating=True):
            if incomplete_update():
                with pending_update_path().open("rb") as marker:
                    legacy_marker = marker.read(31).startswith(b"Installation may be incomplete.")
                if not legacy_marker:
                    raise UpdateError(
                        "A saved update job owns this installation. Resume that exact job; "
                        "the legacy updater cannot replace it with a new target.", needs_repair=True,
                    )
            root = _prepare_source()
            bun = ensure_bun(output=output)
            _mark_installing()
            output("Preparing TUI dependencies…")
            with bun_environment(bun) as env:
                result = _run([bun, "install", "--frozen-lockfile"], cwd=root / "tui", env=env)
            if result.returncode:
                raise UpdateError(f"TUI dependencies failed: {(result.stderr or result.stdout)[-4000:]}")
            output("Building WebUI…")
            from nanobot.webui.build import build_webui_bundle
            build_webui_bundle(
                source_dir=root / "webui", dist_dir=root / "nanobot/web/dist",
                runner=bun, output=output,
            )
            output("Synchronizing Python dependencies…")
            _install(["--editable", str(root)])
            expected = str(tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"])
            source = str(root)
            output("Verifying the installed version…")
            _verify_installation(expected, source)
            pending_update_path().unlink()
            return {"version": expected, "source": source, "requires_restart": True}
    except InstallationBusyError as exc:
        raise UpdateError(str(exc), needs_repair=incomplete_update()) from exc
    except Exception as exc:
        if incomplete_update():
            raise UpdateError(
                f"{exc}\nInstallation may be incomplete. Stop nanobot and retry the same update "
                "from its Python environment before restarting. No automatic rollback was performed.",
                needs_repair=True,
            ) from exc
        raise
