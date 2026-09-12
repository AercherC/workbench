"""
bash / shell 命令语义剖析（Action Semantics Layer 的 shell 子模块）。

职责：只做一件事——判定 bash 命令"是否属于验证行为"（is_verification，
沿用原 activity 层 _VERIFY_HINTS 子串口径）。该判定是 Eval 对账的关键依赖：
运行时 verification_events 与离线 test.finished 计数必须同口径。

历史注记（2026-09-11 清理）：本模块原还有 profile_shell_effect / retry_safety_for_effect
两套文本级写盘猜测（READ/WRITE 命令表 + 重定向置信规则）。因语义层已拍板"bash 是
黑盒不可信、改动判定只认结构化写工具"，effect 剖析的唯一消费方（Tracker 的 shell
DEFINITE 口径与 RetrySafety 派生）已删除，黑盒口径下 bash effect 恒为 POSSIBLE，
整套猜测机制随之退役——权限层（policy.py）如需命令级判断应走沙箱而非正则。

- 本模块**不依赖** core/events（导入方向铁律：core/actions 不 import core/events）。
"""

# 判定为"验证"行为的关键词（跑测试 / 静态检查）。
# 原样搬移自 activity._VERIFY_HINTS（2026-09 前 activity 层口径），保证 classify_tool
# 派生等价：子串匹配、对整条命令小写后逐个 hint 判断。
VERIFICATION_HINTS: tuple[str, ...] = (
    "pytest",
    "unittest",
    "npm test",
    "npm run test",
    "npm run lint",
    "pnpm test",
    "yarn test",
    "vitest",
    "jest",
    "cargo test",
    "go test",
    "ruff",
    "mypy",
    "pyright",
    "tsc",
)


# 判断命令是否属于验证行为（与原 activity._looks_like_verification 逐字节等价）
def is_verification_command(command: str | None) -> bool:
    """对整条命令做小写子串匹配，命中 VERIFICATION_HINTS 之一即为验证行为。"""
    if not isinstance(command, str):
        return False
    lowered = command.lower()
    return any(hint in lowered for hint in VERIFICATION_HINTS)


__all__ = ["VERIFICATION_HINTS", "is_verification_command"]
