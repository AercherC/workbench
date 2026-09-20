"""
权限规则决策器。

职责：依据工具名、参数和已保存规则计算允许、询问或拒绝。
架构位置：位于 Agent 能力执行层，由 AgentLoop 调用，并受工具注册、权限和外部协议约束。
主要流程：按优先级匹配显式规则与默认策略，输出标准决定供 PermissionManager 执行。
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Any

from kama_claude.core.tools.workspace import resolve_workspace_path

logger = logging.getLogger(__name__)


class PermissionMode(StrEnum):
    """权限运行模式：询问模式或当前会话的完全访问模式。"""

    ASK = "ask"
    FULL_ACCESS = "full_access"


class PermissionInteraction(StrEnum):
    """权限交互方式：可等待人工回复，或在无人值守场景立即拒绝 ASK。"""

    INTERACTIVE = "interactive"
    UNATTENDED = "unattended"


# 将配置和 IPC 输入统一为内部权限模式，并兼容旧的 auto 配置值
def normalize_permission_mode(value: str | PermissionMode) -> PermissionMode:
    """规范化权限模式；旧 auto 映射到 full_access 并记录弃用告警。"""
    if isinstance(value, PermissionMode):
        return value
    if value == "auto":
        logger.warning("permission mode 'auto' is deprecated; use 'full_access'")
        return PermissionMode.FULL_ACCESS
    try:
        return PermissionMode(value)
    except ValueError:
        raise ValueError(f"unknown permission mode: {value!r}") from None


class PermissionDecision(StrEnum):
    """表示权限系统的允许、拒绝或询问三种决策。"""

    ALLOW = "allow"
    DENY = "deny"
    ASK = "ask"


@dataclass(frozen=True)
class PolicyEvaluation:
    """保存策略决定及其可选的稳定原因，不扩展 PermissionDecision 状态机。"""

    decision: PermissionDecision
    reason: str | None = None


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

# 只从 shell token 起点提取根路径；带空格的引号路径必须作为完整 token 解析。
_ABSOLUTE_PATH_TOKEN_RE = re.compile(
    r'''(?:^|[\s;&|<>])(?:
        "(?P<double>(?:[A-Za-z]:[\\/]|/|~)[^"]*)"
        | '(?P<single>(?:[A-Za-z]:[\\/]|/|~)[^']*)'
        | (?P<bare>(?:[A-Za-z]:[\\/]|/|~)[^"'\s;&|<>]*)
    )''',
    re.VERBOSE,
)
_HEREDOC_MARKER_RE = re.compile(
    r'''<<-?\s*(?P<quote>["']?)(?P<delimiter>[A-Za-z_][A-Za-z0-9_]*)(?P=quote)(?:\s|$)'''
)


# 只过滤 heredoc 中的注释行，保留数据体里的明显绝对路径以维持保守边界。
def _shell_text_without_heredocs(command: str) -> str:
    """过滤已闭合 heredoc 的注释行；未闭合时保留原文以维持保守判定。"""
    visible_lines: list[str] = []
    delimiter: str | None = None
    for line in command.splitlines(keepends=True):
        if delimiter is not None:
            if line.strip() == delimiter:
                delimiter = None
            elif not line.lstrip().startswith("#"):
                visible_lines.append(line)
            continue
        visible_lines.append(line)
        marker = _HEREDOC_MARKER_RE.search(line)
        if marker is not None:
            delimiter = marker.group("delimiter")
    return command if delimiter is not None else "".join(visible_lines)


def _absolute_path_candidates(command: str) -> list[str]:
    """提取自身以 POSIX、Windows 根或 tilde 开头的 shell 路径 token。"""
    shell_text = _shell_text_without_heredocs(command)
    return [
        next(
            value
            for value in (
                match.group("double"),
                match.group("single"),
                match.group("bare"),
            )
            if value is not None
        )
        for match in _ABSOLUTE_PATH_TOKEN_RE.finditer(shell_text)
    ]


def _resolve_literal_workspace_path(
    raw: str,
    workspace: Path | None,
    cwd: Path | None,
) -> Path | None:
    """解析不含动态展开或 glob 的字面路径；不能证明在 workspace 内则返回 None。"""
    if workspace is None:
        return None
    candidate = raw.strip("'\"")
    if (
        not candidate
        or candidate.startswith(("~", "$", "${"))
        or any(char in candidate for char in "*?[]")
    ):
        return None
    return resolve_workspace_path(candidate, workspace, base=cwd)


# 判断一个 shell 路径是否能被证明仍在会话 workspace 内
def _path_is_inside_workspace(
    raw: str,
    workspace: Path | None,
    cwd: Path | None,
) -> bool:
    """解析字面路径并检查最终真实路径是否位于 workspace 内。"""
    return _resolve_literal_workspace_path(raw, workspace, cwd) is not None


# 判断简单 cd 是否只在 workspace 内移动；动态或复合 shell 语法一律不放宽
def _simple_cd_is_inside(
    command: str,
    workspace: Path | None,
    cwd: Path | None,
) -> bool:
    """只接受字面 cd <path> [&&|; 后续命令]，其余形式保守判为未知。"""
    if workspace is None:
        return False
    match = re.match(
        r'''^\s*cd\s+("(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*'|[^\s;&|]+)
        (?:\s*(?:&&|;)\s*([\s\S]*))?\s*$''',
        command,
        re.VERBOSE,
    )
    if match is None:
        return False
    target = match.group(1)
    # 无参数 cd 会跳到用户 home，cd - 会跳到 shell 的历史目录，二者都无法证明在 workspace 内。
    if target == "-":
        return False
    resolved_target = _resolve_literal_workspace_path(target, workspace, cwd)
    if resolved_target is None:
        return False
    suffix = match.group(2)
    return suffix is None or not matches_outside_cwd(
        suffix,
        workspace=workspace,
        cwd=resolved_target,
    )


# 判断 bash 命令是否命中 workspace 外启发式规则；可证明在 workspace 内的字面路径和简单 cd 放行
def matches_outside_cwd(
    command: str,
    workspace: Path | None = None,
    cwd: Path | None = None,
    requested_cwd: str | None = None,
) -> bool:
    """保守识别越界 shell；workspace 未提供时保持历史的全量启发式。"""
    if requested_cwd is not None:
        if workspace is None or not _path_is_inside_workspace(requested_cwd, workspace, cwd):
            return True

    # workspace 绑定后，简单的字面 cd 可以用真实路径边界证明安全。
    if re.search(r"(^|[;&|]\s*)cd(?:\s|$)", command):
        if _simple_cd_is_inside(command, workspace, cwd):
            command = ""
        else:
            return True

    if workspace is None:
        return any(pat.search(command) for pat in _OUTSIDE_CWD_RE)

    # 动态 HOME 永远不能由 workspace 证明；PWD 只有在没有 cd 且直接引用当前目录时可接受。
    if re.search(r"\$\{?HOME\b", command):
        return True
    if re.search(r"\$\{?PWD\b", command) and "cd" in command:
        return True

    # 检查命令中的绝对/根路径字面量。路径在 workspace 内时不再制造误报，
    # 但无法可靠分词的复杂 shell 仍保守保留 ASK。
    for token in _absolute_path_candidates(command):
        # /dev/null 是 shell 的标准 discard sink；其它 /dev 路径仍按越界处理。
        if token == "/dev/null":
            continue
        if token.startswith("~") or not _path_is_inside_workspace(token, workspace, cwd):
            return True
    if re.search(r"(^|\s)\.\.(?:/|\\|$|\s)", command):
        # 只有能解析为 workspace 内的完整字面 token 才可放行路径穿越。
        traversal_tokens = re.findall(r"[^\s;&|]+", command)
        if not any(
            ".." in token and _path_is_inside_workspace(token, workspace, cwd)
            for token in traversal_tokens
        ):
            return True
    return False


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
# 自定义 policies / always-allow 缓存 / auto 档都不能绕过（对齐 CC 的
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
        preview = f"{key}={val!r}"
        if tool_name == "bash" and params.get("cwd") is not None:
            preview += f", cwd={str(params['cwd'])!r}"
        return preview[:_PREVIEW_MAX] if len(preview) > _PREVIEW_MAX else preview
    snippet = str(params)
    return snippet[:_PREVIEW_MAX] if len(snippet) > _PREVIEW_MAX else snippet


# 对工具 + 参数执行 5 层静态策略评估，同时保留上层反馈所需的稳定原因
def evaluate_with_reason(
    tool_name: str,
    params: dict[str, Any],
    policy: ToolPolicy | None = None,
    *,
    workspace: Path | None = None,
    cwd: Path | None = None,
    mode: PermissionMode | str = PermissionMode.ASK,
) -> PolicyEvaluation:
    """按固定优先级返回决定及原因；原因不改变权限决策本身。"""
    mode = normalize_permission_mode(mode)
    effective_policy = policy if policy is not None else DEFAULT_POLICIES.get(tool_name)
    command = str(params.get("command", "")) if tool_name == "bash" else ""

    # Tier 0: 基线危险命令黑名单（全档硬生效，先于任何自定义策略与模式）
    if command and matches_baseline_deny(command):
        return PolicyEvaluation(PermissionDecision.DENY, "policy")

    # Tier 1: deny_patterns (bash only)
    if command and effective_policy is not None:
        for pat in effective_policy.deny_patterns:
            if re.search(pat, command):
                return PolicyEvaluation(PermissionDecision.DENY, "policy")

    # Tier 2: workspace 外命令强制 ASK；Full Access 也不能越过 bash 的目录边界。
    outside_cwd = bool(
        command
        and matches_outside_cwd(
            command,
            workspace=workspace,
            cwd=cwd,
            requested_cwd=(
                str(params.get("cwd")) if params.get("cwd") is not None else None
            ),
        )
    )
    if outside_cwd:
        return PolicyEvaluation(PermissionDecision.ASK, "workspace_boundary")

    # 未登记工具没有安全的 Full Access 默认策略，必须先回到 ASK，随后由
    # PermissionManager 根据交互方式决定等待人工审批还是直接拒绝。
    if effective_policy is None:
        return PolicyEvaluation(_UNKNOWN_TOOL_DEFAULT)

    # Full Access 只越过普通询问；基线拒绝、显式 deny 和 workspace 边界已生效。
    if mode == PermissionMode.FULL_ACCESS:
        return PolicyEvaluation(PermissionDecision.ALLOW)

    # Tier 3: allow_patterns (bash only)
    if command and effective_policy is not None:
        for pat in effective_policy.allow_patterns:
            if re.search(pat, command):
                return PolicyEvaluation(PermissionDecision.ALLOW)

    # Tier 4: 已登记工具使用其默认策略。
    reason = "policy" if effective_policy.default == PermissionDecision.DENY else None
    return PolicyEvaluation(effective_policy.default, reason)


# 兼容旧调用方：已有代码只需要 PermissionDecision 时继续使用此 wrapper。
def evaluate(
    tool_name: str,
    params: dict[str, Any],
    policy: ToolPolicy | None = None,
    *,
    workspace: Path | None = None,
    cwd: Path | None = None,
    mode: PermissionMode | str = PermissionMode.ASK,
) -> PermissionDecision:
    """在唯一策略入口按固定优先级返回 ALLOW、DENY 或 ASK。"""
    return evaluate_with_reason(
        tool_name,
        params,
        policy,
        workspace=workspace,
        cwd=cwd,
        mode=mode,
    ).decision
