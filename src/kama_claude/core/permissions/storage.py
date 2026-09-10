"""
权限规则持久化。

职责：把用户选择"永久允许 / 永久拒绝"的工具规则以 TOML 读写到 policy.toml。
架构位置：位于 Agent 能力执行层，由 AgentLoop 调用，并受工具注册、权限和外部协议约束。
主要流程：PermissionManager 启动时读取规则表，用户选择 always 时写回，文件损坏则降级为空表。
"""

from __future__ import annotations

import logging
import tomllib
from pathlib import Path

logger = logging.getLogger(__name__)

# policy.toml 的固定表名：规则形如 [always] 下的 tool_name = "allow" | "deny"
_SECTION = "always"
_HEADER = (
    "# ~/.kama/policy.toml\n"
    "# 由 kama-core 自动管理，手动编辑生效但格式须正确\n"
    "\n"
)
_VALID_DECISIONS = ("allow", "deny")


# 读取 [always] 表 → {tool_name: "allow"|"deny"}；缺失、不可读或格式错误时返回空表
def load_policy_file(path: Path) -> dict[str, str]:
    try:
        raw = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return {}
    except OSError as exc:
        logger.warning("permission: cannot read policy file %s: %s", path, exc)
        return {}

    try:
        data = tomllib.loads(raw)
    except tomllib.TOMLDecodeError as exc:
        logger.warning("permission: invalid TOML in %s: %s", path, exc)
        return {}

    section = data.get(_SECTION)
    if not isinstance(section, dict):
        return {}

    rules: dict[str, str] = {}
    for tool_name, decision in section.items():
        value = str(decision).lower()
        if value in _VALID_DECISIONS:
            rules[str(tool_name)] = value
        else:
            logger.warning(
                "permission: ignoring invalid decision %r for tool %s", decision, tool_name
            )
    return rules


# 把规则表覆写回 [always] 表；父目录不存在时自动创建
def save_policy_file(rules: dict[str, str], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = [_HEADER, f"[{_SECTION}]\n"]
    for tool_name in sorted(rules):
        lines.append(f'{tool_name} = "{rules[tool_name]}"\n')
    path.write_text("".join(lines), encoding="utf-8")
