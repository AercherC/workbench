"""Give nanobot processes recognizable operating-system names."""

from __future__ import annotations

import hashlib
import os
import sys
from pathlib import Path
from typing import Final

_ROLES: Final = {"agent", "gateway", "webui"}


def cli_program_name() -> str:
    """识别 Workbench 的安装命令或模块入口，旧入口沿用原有命令名。"""
    launcher = Path(sys.argv[0])
    is_module = launcher.name == "__main__.py" and launcher.parent.name == "workbench"
    return "workbench" if is_module or launcher.stem.lower() == "workbench" else "nanobot"


def _set_process_title(title: str) -> None:
    if sys.platform == "linux":
        os.environ.setdefault("SPT_NOENV", "1")
    from setproctitle import setproctitle

    setproctitle(title)


def set_cli_process_identity(args: list[str]) -> None:
    """按入口名称和运行角色设置 POSIX 进程名。"""
    if os.name == "nt":
        # Windows process managers use the console launcher's executable name,
        # which packaging already generates as ``nanobot.exe``.
        return
    role = args[0] if args and args[0] in _ROLES else None
    name = cli_program_name()
    _set_process_title(f"{name}-{role}" if role else name)


def named_executable(executable: str, *, name: str, directory: Path) -> str:
    """Return a stable POSIX symlink whose basename identifies a child process."""
    if os.name == "nt":
        return executable
    try:
        target = Path(executable).resolve(strict=True)
        digest = hashlib.sha256(os.fsencode(target)).hexdigest()[:12]
        link_dir = directory / digest
        link = link_dir / name
        link_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        if link.is_symlink() and link.resolve(strict=False) == target:
            return str(link)
        if link.exists():
            return executable
        pending = link.with_name(f".{name}.{os.getpid()}")
        pending.unlink(missing_ok=True)
        pending.symlink_to(target)
        os.replace(pending, link)
    except OSError:
        return executable
    return str(link)
