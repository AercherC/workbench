"""
权限规则决策器。

职责：依据工具名、参数和已保存规则计算允许、询问或拒绝。
架构位置：位于 Agent 能力执行层，由 AgentLoop 调用，并受工具注册、权限和外部协议约束。
主要流程：按优先级匹配显式规则与默认策略，输出标准决定供 PermissionManager 执行。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any


class PermissionDecision(StrEnum):
    """表示权限系统的允许、拒绝或询问三种决策。"""

    ALLOW = "allow"
    DENY = "deny"
    ASK = "ask"


# 检测 bash 命令是否操作 cwd 之外路径的正则规则列表（强制触发 ASK，不可被 allow_patterns 绕过）
OUTSIDE_CWD_HEURISTICS: list[str] = [
    r"(^|\s)/[^\s]",              # absolute path
    r"(^|\s)~",                   # tilde home
    r"(^|\s)\.\.(/|$|\s)",        # parent traversal
    r"\$\{?HOME\b",               # $HOME variable
    r"\$\{?PWD\b",                # $PWD variable
    r"(^|\s|;|&&|\|\|)cd(\s|$)",  # explicit cd
]

_OUTSIDE_CWD_RE: list[re.Pattern[str]] = [re.compile(p) for p in OUTSIDE_CWD_HEURISTICS]


# 判断 bash 命令是否命中 outside-cwd 启发式规则
def matches_outside_cwd(command: str) -> bool:
    return any(pat.search(command) for pat in _OUTSIDE_CWD_RE)


@dataclass
class ToolPolicy:
    """保存工具权限规则，并按工具及参数计算最终决策。"""

    default: PermissionDecision
    allow_patterns: list[str] = field(default_factory=list)
    deny_patterns: list[str] = field(default_factory=list)


DEFAULT_POLICIES: dict[str, ToolPolicy] = {
    "bash":       ToolPolicy(default=PermissionDecision.ASK),
    "write_file": ToolPolicy(default=PermissionDecision.ASK),
    "edit":       ToolPolicy(default=PermissionDecision.ASK),
    "read_file":  ToolPolicy(default=PermissionDecision.ALLOW),
    "list_dir":   ToolPolicy(default=PermissionDecision.ALLOW),
    "glob":       ToolPolicy(default=PermissionDecision.ALLOW),
    "grep":       ToolPolicy(default=PermissionDecision.ALLOW),
    "note_save":  ToolPolicy(default=PermissionDecision.ALLOW),
    # 规划类工具只读写 run 目录内的 plan.json，无外部副作用，显式放行
    # （未登记工具兜底 ASK，曾导致 task_* 每次调用都弹审批）
    "task_plan":  ToolPolicy(default=PermissionDecision.ALLOW),
    "task_update": ToolPolicy(default=PermissionDecision.ALLOW),
    "task_list":  ToolPolicy(default=PermissionDecision.ALLOW),
    "task_get":   ToolPolicy(default=PermissionDecision.ALLOW),
}

# 基线危险命令黑名单（bash only）：全档硬生效的安全网，优先级高于一切自定义策略——
# 自定义 policies / always-allow 缓存 / auto|sandbox 档都不能绕过（对齐 CC 的
# deny-first 口径："Explicit deny rules still apply" 连 hook 的 allow 都不能覆盖）。
# 只拦系统级破坏形态，不碰工作区相对操作；工作区外的普通读写仍走 outside-cwd ASK 闸门。
BASELINE_DENY_PATTERNS: list[str] = [
    # rm 递归强删指向家目录/根（含通配尾）。-r/-f 两个 flag 用 lookahead 在 rm 段内
    # 任意位置匹配（"-rf"/"-fr"/"rm -r -f /" 都是单个 flag token 内含两个字母，
    # 所以匹配 -[a-z]*r 与 -[a-z]*f 而非独立 token）；
    # ~/subdir 与 /tmp/x 不拦——交给 outside-cwd 闸门
    r"rm\s+(?=[^|;&\n]*-[a-z]*r)(?=[^|;&\n]*-[a-z]*f)[^|;&\n]*\s+(?:~|\$\{?HOME\}?|/)/?(?:\s|$|\*)",
    # 下载内容管道直接进 shell 执行
    r"(curl|wget)[^\n|;&]*\|\s*(sudo\s+)?(ba)?sh\b",
    # 格式化文件系统 / 直写块设备
    r"mkfs(\.\w+)?\b",
    r"dd\s+[^;\n]*\bof=/dev/",
    # fork bomb 经典形态
    r":\(\)\{\s*:\|:&\s*\};:",
    # 关机重启（仅拦命令位置，echo reboot 等字符串不拦）
    r"(^|[;&|]\s*)(sudo\s+)?(shutdown|reboot|halt|poweroff)\b",
]

_BASELINE_DENY_RE: list[re.Pattern[str]] = [re.compile(p) for p in BASELINE_DENY_PATTERNS]


# 判断 bash 命令是否命中基线危险命令黑名单（全档硬生效）
def matches_baseline_deny(command: str) -> bool:
    return any(pat.search(command) for pat in _BASELINE_DENY_RE)

# 未在 DEFAULT_POLICIES 中登记的工具的兜底策略
_UNKNOWN_TOOL_DEFAULT = PermissionDecision.ASK

# bash 参数中展示用的关键字段映射
_PREVIEW_KEY: dict[str, str] = {
    "bash":       "command",
    "read_file":  "path",
    "write_file": "path",
    "edit":       "path",
    "glob":       "pattern",
    "grep":       "pattern",
    "list_dir":   "path",
    "note_save":  "content",
}
_PREVIEW_MAX = 60


# 为权限审批事件生成人类可读的参数摘要
def param_preview(tool_name: str, params: dict[str, Any]) -> str:
    key = _PREVIEW_KEY.get(tool_name)
    if key and key in params:
        val = str(params[key])
        if len(val) > _PREVIEW_MAX:
            val = val[:_PREVIEW_MAX] + "…"
        return f"{key}={val!r}"
    snippet = str(params)
    return snippet[:_PREVIEW_MAX] if len(snippet) > _PREVIEW_MAX else snippet


# 对工具 + 参数执行 5 层静态策略评估，返回 ALLOW/DENY/ASK
def evaluate(
    tool_name: str,
    params: dict[str, Any],
    policy: ToolPolicy | None = None,
) -> PermissionDecision:
    if policy is None:
        policy = DEFAULT_POLICIES.get(tool_name)

    if policy is None:
        return _UNKNOWN_TOOL_DEFAULT

    command = str(params.get("command", "")) if tool_name == "bash" else ""

    # Tier 0: 基线危险命令黑名单（全档硬生效，先于任何自定义策略与模式）
    if command and matches_baseline_deny(command):
        return PermissionDecision.DENY

    # Tier 1: deny_patterns (bash only)
    if command:
        for pat in policy.deny_patterns:
            if re.search(pat, command):
                return PermissionDecision.DENY

    # Tier 2: OUTSIDE_CWD_HEURISTICS — forced ASK, not bypassable
    if command and matches_outside_cwd(command):
        return PermissionDecision.ASK

    # Tier 3: allow_patterns (bash only)
    if command:
        for pat in policy.allow_patterns:
            if re.search(pat, command):
                return PermissionDecision.ALLOW

    # Tier 4: tool default
    return policy.default

