"""Real-Task Acceptance v2 的稳定 schema 与枚举定义。"""

from __future__ import annotations

from typing import Final

SCHEMA_VERSION: Final = 2

# 当前 RTA 只描述本机开发评测，不把宿主执行误报为文件系统隔离。
EXECUTION_MODE: Final = "local"
FILESYSTEM_ISOLATED: Final = False
BENCHMARK_CLASS: Final = "development_eval"

# 题本、prompt、Oracle validation 和实际 runner 共用这一条公开测试命令。
CANONICAL_PUBLIC_TEST_COMMAND: Final[tuple[str, ...]] = (
    "python",
    "-m",
    "unittest",
    "discover",
    "-s",
    "tests",
    "-p",
    "test_public.py",
)

EXECUTION_STATUSES: Final[frozenset[str]] = frozenset(
    {"completed", "agent_terminated", "runtime_error", "infra_interrupted"}
)
VERIFIER_STATUSES: Final[frozenset[str]] = frozenset(
    {"pass", "fail", "not_run", "invalid"}
)
OUTCOMES: Final[frozenset[str]] = frozenset(
    {"PASS", "FAIL_AGENT", "FAIL_RUNTIME", "INFRA_ABORT", "HARNESS_INVALID"}
)
RECOVERY_COVERAGES: Final[frozenset[str]] = frozenset(
    {"EXERCISED", "NOT_EXERCISED"}
)


def canonical_command_list() -> list[str]:
    """返回可写入 JSON 的 canonical command 副本，避免调用方修改常量。"""

    return list(CANONICAL_PUBLIC_TEST_COMMAND)
