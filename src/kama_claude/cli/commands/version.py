"""
版本查询命令。

职责：打印当前运行时版本与解释器信息，是环境排查的第一步。
架构位置：位于命令行适配层，上游是终端参数或输入，下游是 IPC 客户端及 Core 服务。
主要流程：读取包级 __version__，输出运行时标识，供用户确认客户端与服务端是否一致。
"""

from __future__ import annotations

import platform
import sys

import kama_claude


# 执行 kama --version / kama version 命令
def cmd_version() -> None:
    print(f"KamaClaude {kama_claude.__version__}")
    print(f"python     {platform.python_version()}")
    print(f"executable {sys.executable}")
