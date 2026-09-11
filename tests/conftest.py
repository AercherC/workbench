"""
测试环境与共享夹具单元测试。

职责：验证测试环境与共享夹具的正常路径、错误边界和关键副作用，防止实现变更破坏既有契约。
架构位置：位于测试层，不参与生产运行；用于约束对应模块的公开行为和回归边界。
主要流程：通过夹具或 mock 准备输入，调用被测公开接口，再断言返回值、事件、状态或持久化结果。
"""

from __future__ import annotations

import asyncio
import os
import socket
import subprocess
import sys
import time
from collections.abc import AsyncGenerator
from pathlib import Path

import pytest


@pytest.fixture
def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    return port  # socket released; daemon can bind to this port


@pytest.fixture
def daemon_sessions_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """daemon 独占的会话目录。

    单独暴露成夹具，便于测试在启动前后直接落盘/检查会话文件（例如构造"空会话残留"）。
    """
    return tmp_path_factory.mktemp("kama-sessions")


@pytest.fixture
async def running_daemon(
    free_port: int, daemon_sessions_dir: Path
) -> AsyncGenerator[subprocess.Popen[bytes], None]:
    env = os.environ.copy()
    env["KAMA_PORT"] = str(free_port)
    env["KAMA_LOG_FILE"] = ""
    env["KAMA_LOG_LEVEL"] = "WARNING"
    # 会话目录隔离：daemon 默认把会话写进工作区的 .kama/sessions（真实用户目录），
    # 若不重定向，每跑一次集成测试都会往用户历史里塞测试会话。
    env["KAMA_SESSIONS_DIR"] = str(daemon_sessions_dir)

    proc = subprocess.Popen([sys.executable, "-m", "kama_claude.core"], env=env)

    # 首个子进程冷启动（导入 anthropic 等重依赖）在 Windows 上可能超过 3 秒，
    # 放宽窗口避免偶发的启动超时误报
    deadline = time.monotonic() + 10.0
    while time.monotonic() < deadline:
        await asyncio.sleep(0.05)
        try:
            _reader, writer = await asyncio.open_connection("127.0.0.1", free_port)
            writer.close()
            await writer.wait_closed()
            break
        except (ConnectionRefusedError, OSError):
            pass
    else:
        proc.terminate()
        proc.wait()
        pytest.fail("Daemon did not start within 3 seconds")

    yield proc

    proc.terminate()
    try:
        proc.wait(timeout=2)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait()
