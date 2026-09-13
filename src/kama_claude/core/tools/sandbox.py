"""
bash 沙箱执行载体（D1 sandbox 档）。

职责：为 bash 工具提供"执行落点在隔离环境"的载体抽象——v0 载体优先级：
WSL2 发行版（Windows 宿主）→ Docker 容器。文件工具仍在宿主进程内跑，
workspace 通过 WSL 自动挂载（/mnt/<盘>/...）或 Docker 卷挂载保持一致。
架构位置：位于工具能力层，由 runner 装配注入 BashTool，daemon 启动时可用性校验。

安全边界（与设计文档一致）：
- sandbox 档的权限决策与 auto 档相同（ASK 自动放行、deny 全档硬生效）；
  沙箱改变的是 bash 的执行落点，不是权限判定；
- 载体不可用时 fail-fast（daemon 启动即退出）——安全档位静默降级为
  非沙箱执行是安全谎言，绝不允许；
- 沙箱是独立 OS 环境，不是完备 jail：v0 边界与 CC 口径一致——降低风险，
  不承诺绝对隔离。
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

# Windows 上控制台程序（wsl.exe/docker.exe）需要 CREATE_NO_WINDOW，否则每次执行闪窗
_CHILD_CREATION_FLAGS = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0


@dataclass
class SandboxSpec:
    """沙箱载体配置（来自 [permission] 段）。"""

    carrier: str = "auto"          # "auto" | "wsl" | "docker"
    wsl_distro: str | None = None  # WSL 发行版名；None 用默认发行版
    docker_image: str | None = None  # Docker 镜像；None 用内置默认


# 生成 WSL2 载体的执行 argv：wsl.exe [-d <distro>] --cd <workspace> bash -c <command>
# --cd 接受 Windows 路径，WSL 自动映射到 /mnt/...，模型看到的相对路径语义不变
def wsl_command_args(command: str, workspace: Path | None, distro: str | None) -> list[str]:
    args = ["wsl.exe"]
    if distro:
        args += ["-d", distro]
    if workspace is not None:
        args += ["--cd", str(workspace)]
    args += ["bash", "-c", command]
    return args


# 生成 Docker 载体的执行 argv：docker run --rm -v <ws>:<mount> -w <mount> <image> bash -c <cmd>
def docker_command_args(
    command: str, workspace: Path | None, image: str
) -> list[str]:
    mount = "/workspace"
    args = ["docker", "run", "--rm"]
    if workspace is not None:
        # Windows 路径转 Docker 卷语法：C:\a\b → //c/a/b（Git Bash/Win32 兼容形式）
        win = str(workspace)
        if len(win) >= 2 and win[1] == ":":
            win = "//" + win[0].lower() + win[2:].replace("\\", "/")
        args += ["-v", f"{win}:{mount}", "-w", mount]
    args += [image, "bash", "-c", command]
    return args


# 探测 WSL2 是否真正可用。两层校验：
# 1) wsl.exe 常驻 System32（未装 WSL 也有 stub，--status 以非零码退出），必须真实跑进程；
# 2) "包已装但虚拟机平台未激活"的窗口期 --status 也 exit 0（2026-09-13 实测），
#    再用 --exec true 验证发行版真实可执行（冷启动首次可能需数十秒，放宽超时）。
# 指定 distro 时探指定发行版（与执行路径的 -d 参数一致）
def _wsl_available(distro: str | None = None) -> bool:
    if shutil.which("wsl.exe") is None:
        return False
    try:
        status = subprocess.run(
            ["wsl.exe", "--status"],
            capture_output=True,
            timeout=30,
            creationflags=_CHILD_CREATION_FLAGS,
        )
        if status.returncode != 0:
            return False
        args = ["wsl.exe"]
        if distro:
            args += ["-d", distro]
        args += ["--exec", "true"]
        probe = subprocess.run(
            args,
            capture_output=True,
            timeout=90,
            creationflags=_CHILD_CREATION_FLAGS,
        )
        return probe.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


# 探测 Docker 载体是否可用：不仅要在 PATH 上，daemon 还得真实在跑（docker info）
def _docker_available() -> bool:
    if shutil.which("docker") is None:
        return False
    try:
        proc = subprocess.run(
            ["docker", "info", "--format", "ok"],
            capture_output=True,
            timeout=15,
            creationflags=_CHILD_CREATION_FLAGS,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return proc.returncode == 0


# 按 spec 解析可用的沙箱载体；none 时返回 None（调用方决定 fail-fast 或降级）
def resolve_sandbox_carrier(spec: SandboxSpec) -> str | None:
    if spec.carrier == "wsl":
        return "wsl" if _wsl_available(spec.wsl_distro) else None
    if spec.carrier == "docker":
        return "docker" if _docker_available() else None
    if _wsl_available(spec.wsl_distro):
        return "wsl"
    if _docker_available():
        return "docker"
    return None


# sandbox 档的启动期硬校验：载体不可用直接抛错（调用方 fail-fast 退出进程）
def ensure_sandbox_available(spec: SandboxSpec) -> str:
    carrier = resolve_sandbox_carrier(spec)
    if carrier is None:
        raise RuntimeError(
            "[permission] mode = 'sandbox' requires an execution carrier "
            "(WSL2 or Docker) but neither is available on this machine. "
            "Install WSL2 (`wsl --install`) or Docker Desktop, or set "
            "[permission] mode to 'ask'/'auto'. Refusing to run a sandbox "
            "mode without isolation."
        )
    return carrier


# 用解析出的载体执行 bash 命令：返回完整 argv 列表
def sandbox_command_args(
    carrier: str, spec: SandboxSpec, command: str, workspace: Path | None
) -> list[str]:
    if carrier == "wsl":
        return wsl_command_args(command, workspace, spec.wsl_distro)
    if carrier == "docker":
        image = spec.docker_image or "debian:stable-slim"
        return docker_command_args(command, workspace, image)
    raise ValueError(f"unknown sandbox carrier: {carrier!r}")
