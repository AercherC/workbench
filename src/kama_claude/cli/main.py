"""
CLI 参数分发器。

职责：定义 kama 命令树，是普通终端用户进入系统的第一层。
架构位置：位于命令行适配层，上游是终端参数或输入，下游是 IPC 客户端及 Core 服务。
主要流程：构建参数解析器，匹配子命令并调用 commands 中对应处理函数。
"""

from __future__ import annotations

import argparse
import sys

from kama_claude.cli.commands.chat import cmd_chat
from kama_claude.cli.commands.core import cmd_core_start, cmd_core_status, cmd_core_stop
from kama_claude.cli.commands.ping import cmd_ping
from kama_claude.cli.commands.run import cmd_run
from kama_claude.cli.commands.sessions import cmd_sessions_list, cmd_sessions_prune
from kama_claude.cli.commands.trace import cmd_trace
from kama_claude.cli.commands.version import cmd_version
from kama_claude.core.config import get_config
from kama_claude.core.logging_setup import setup_logging


# CLI 主入口：解析命令行参数并分发到对应子命令
def main() -> None:
    parser = argparse.ArgumentParser(prog="kama", description="KamaClaude CLI")
    parser.add_argument("--version", action="store_true", help="Print version and exit")
    subparsers = parser.add_subparsers(dest="command")

    subparsers.add_parser("ping", help="Ping the core daemon")
    chat_parser = subparsers.add_parser("chat", help="Start a multi-turn chat session")
    chat_parser.add_argument(
        "--workspace",
        default=None,
        help="Directory the session binds to (defaults to the current directory)",
    )

    run_parser = subparsers.add_parser("run", help="Run an agent task")
    run_parser.add_argument("--goal", required=True, help="Goal for the agent to accomplish")

    core_parser = subparsers.add_parser("core", help="Manage the core daemon")
    core_sub = core_parser.add_subparsers(dest="core_command")
    core_sub.add_parser("start", help="Start the daemon in the background")
    core_sub.add_parser("stop", help="Stop the running daemon")
    core_sub.add_parser("status", help="Show daemon status")

    trace_parser = subparsers.add_parser("trace", help="View system trace log")
    trace_parser.add_argument("run_id", nargs="?", default=None, help="Filter by run ID")
    trace_parser.add_argument("--layer", choices=["ipc", "event", "llm"], help="Filter by layer")
    trace_parser.add_argument("--direction", help="Filter by direction (e.g. CORE→LLM)")
    trace_parser.add_argument("--raw", action="store_true", help="Output raw NDJSON")
    trace_parser.add_argument("--follow", "-f", action="store_true", help="Follow new records")

    sessions_parser = subparsers.add_parser("sessions", help="Inspect and tidy local sessions")
    sessions_sub = sessions_parser.add_subparsers(dest="sessions_command")
    list_parser = sessions_sub.add_parser("list", help="List sessions (empty ones hidden)")
    list_parser.add_argument("--all", action="store_true", help="Include empty sessions")
    prune_parser = sessions_sub.add_parser("prune", help="Delete sessions without any messages")
    prune_parser.add_argument(
        "--yes", action="store_true", help="Actually delete (default: dry-run)"
    )

    args = parser.parse_args()

    if args.version:
        cmd_version()
        return

    config = get_config()
    setup_logging(config)

    if args.command == "ping":
        cmd_ping(config)
    elif args.command == "chat":
        cmd_chat(config, workspace=args.workspace)
    elif args.command == "run":
        cmd_run(args.goal, config)
    elif args.command == "core":
        if args.core_command == "start":
            cmd_core_start(config)
        elif args.core_command == "stop":
            cmd_core_stop(config)
        elif args.core_command == "status":
            cmd_core_status(config)
        else:
            core_parser.print_help()
            sys.exit(1)
    elif args.command == "trace":
        cmd_trace(
            args.run_id,
            config,
            layer=args.layer,
            direction=args.direction,
            raw=args.raw,
            follow=args.follow,
        )
    elif args.command == "sessions":
        if args.sessions_command == "list":
            cmd_sessions_list(config, show_all=args.all)
        elif args.sessions_command == "prune":
            cmd_sessions_prune(config, yes=args.yes)
        else:
            sessions_parser.print_help()
            sys.exit(1)
    else:
        parser.print_help()
        sys.exit(1)

