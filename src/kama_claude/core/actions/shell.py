"""
bash / shell 命令语义剖析（Action Semantics Layer 的 shell 子模块）。

职责：对 bash 工具的 command 参数做纯文本级剖析，产出两个语义属性：
WorkspaceEffect（NONE / POSSIBLE / DEFINITE）与 RetrySafety（由 effect 确定性映射），
以及"是否属于验证行为"（is_verification，沿用原 activity 层 _VERIFY_HINTS 子串口径）。

设计约束（Phase 3 方案 §3.2）：
- 剖析是**启发式**，允许漏报（写盘判成 POSSIBLE）——POSSIBLE 本身就是"可能有副作用"的
  正确表达；错误方向代价不对称：把只读命令误判 DEFINITE 会污染 Tracker 的 dirty 标记，
  因此规则整体向"少判 DEFINITE"倾斜；
- 重定向判定必须先剔除引号内文本：实测 `2>&1`、`2>/dev/null` 甚至
  `python -c "print(1 > 0)"` 都含 `>`，裸字符串匹配误报率过高（Observer 校准结论）；
- 本模块**不依赖** core/events（导入方向铁律：core/actions 不 import core/events）。
"""

from __future__ import annotations

from kama_claude.core.actions.model import RetrySafety, WorkspaceEffect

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

# 已知只读命令头（无输出重定向时确定无工作区副作用）
_READ_HEADS = frozenset({
    "pwd", "ls", "dir", "cat", "type", "head", "tail", "wc", "file", "stat",
    "du", "df", "which", "where", "whoami", "hostname", "date", "echo", "printf",
    "env", "printenv", "id", "uname", "grep", "rg", "findstr", "find", "tree",
    "diff", "sort", "uniq", "cut", "awk", "cd", "pushd", "popd", "true", "false",
    "test", "sleep", "basename", "dirname", "realpath", "readlink",
})

# 已知写盘命令头（单命令即有确定性副作用）
_WRITE_HEADS = frozenset({
    "rm", "rmdir", "del", "erase", "mv", "move", "ren", "rename", "cp", "copy",
    "mkdir", "md", "touch", "tee", "chmod", "chown", "ln", "unlink", "shred",
    "truncate", "dd", "attrib", "icacls",
})

# git 子命令分类：写 / 读；其余子命令 → POSSIBLE
_GIT_WRITE_SUBS = frozenset({
    "commit", "add", "checkout", "switch", "restore", "reset", "clean", "stash",
    "merge", "rebase", "revert", "cherry-pick", "push", "pull", "fetch", "tag",
    "rm", "mv", "apply", "am", "clone", "init", "worktree",
})
_GIT_READ_SUBS = frozenset({
    "status", "diff", "log", "show", "rev-parse", "ls-files", "blame", "describe",
    "ls-remote", "reflog", "shortlog", "cat-file", "grep", "help", "version",
})

# JS 包管理器：仅明确的依赖/包管理子命令判 DEFINITE（npm test / npm run 等仍为 POSSIBLE）
_JS_WRITE_SUBS = frozenset({
    "install", "add", "remove", "uninstall", "ci", "update", "init", "publish",
    "link", "unlink", "import",
})
_JS_PKG_HEADS = frozenset({"npm", "pnpm", "yarn", "pnpx", "npx"})

# Python / Rust 包管理器：同上，仅明确子命令判 DEFINITE
_PY_WRITE_SUBS = frozenset({
    "install", "uninstall", "download", "wheel", "sync", "add", "remove",
    "venv", "pip",
})
_PY_PKG_HEADS = frozenset({"pip", "pip3", "uv"})

# 重定向目标在这些值上不构成写盘证据
_REDIRECT_NON_TARGETS = frozenset({"", "&1", "&2", "1", "2", "/dev/null", "nul", "NUL"})

# 复合命令分段操作符（按出现顺序切分；引号内的不切）
_SEG_OPERATORS = ("&&", "||", ";", "|", "\n")


# 判断命令是否属于验证行为（与原 activity._looks_like_verification 逐字节等价）
def is_verification_command(command: str | None) -> bool:
    """对整条命令做小写子串匹配，命中 VERIFICATION_HINTS 之一即为验证行为。"""
    if not isinstance(command, str):
        return False
    lowered = command.lower()
    return any(hint in lowered for hint in VERIFICATION_HINTS)


# 把引号内的文本替换为等长空格，避免字符串里的 `>`、`&&` 干扰剖析
def _blank_quoted(text: str) -> str:
    out: list[str] = []
    quote: str | None = None
    for ch in text:
        if quote is None and ch in ("'", '"'):
            quote = ch
            out.append(" ")
        elif quote is not None:
            out.append(" " if ch != quote else " ")
            if ch == quote:
                quote = None
        else:
            out.append(ch)
    return "".join(out)


# 按复合操作符切分命令为若干段（引号内的操作符不切分）
def _split_segments(command: str) -> list[str]:
    segments: list[str] = []
    buf: list[str] = []
    quote: str | None = None
    i = 0
    while i < len(command):
        ch = command[i]
        if quote is None and ch in ("'", '"'):
            quote = ch
            buf.append(ch)
            i += 1
            continue
        if quote is not None:
            buf.append(ch)
            if ch == quote:
                quote = None
            i += 1
            continue
        two = command[i : i + 2]
        if two in ("&&", "||"):
            segments.append("".join(buf))
            buf = []
            i += 2
            continue
        if ch in (";", "|", "\n"):
            segments.append("".join(buf))
            buf = []
            i += 1
            continue
        buf.append(ch)
        i += 1
    segments.append("".join(buf))
    return segments


# 从一段命令中提取 (head, sub, tokens)：跳过 VAR=value 前缀，取第一个命令与其子命令
def _extract_head(segment: str) -> tuple[str, str, list[str]]:
    tokens = segment.split()
    idx = 0
    while idx < len(tokens):
        tok = tokens[idx]
        # 环境变量前缀：FOO=bar（等号前是合法标识符且非 ==/>= 之类）
        if "=" in tok and not tok.startswith("-") and tok.index("=") > 0:
            name = tok[: tok.index("=")]
            if name.replace("_", "a").isalnum() and not name[0].isdigit():
                idx += 1
                continue
        break
    if idx >= len(tokens):
        return "", "", []
    head = tokens[idx].lstrip("(").lower()
    sub = tokens[idx + 1].lstrip("(").lower() if idx + 1 < len(tokens) else ""
    return head, sub, [t.lstrip("(") for t in tokens[idx:]]


# 判断一段命令是否含"指向文件目标"的输出重定向（写盘证据）
def _has_file_redirect(segment: str) -> bool:
    blanked = _blank_quoted(segment)
    i = 0
    n = len(blanked)
    while i < n:
        if blanked[i] != ">":
            i += 1
            continue
        j = i + 1
        if j < n and blanked[j] == ">":  # >> 追加，同样是写
            j += 1
        # 跳过紧随的 &
        if j < n and blanked[j] == "&":
            j += 1
        # 目标：跳过空白后取到下一个空白为止（与 token 合写如 >out.txt 均覆盖）
        while j < n and blanked[j].isspace():
            j += 1
        end = j
        while end < n and not blanked[end].isspace():
            end += 1
        target = blanked[j:end].strip("\"'")
        # 目标为空：形如 `cmd >`（残缺命令）——保守视为写盘证据
        if target not in _REDIRECT_NON_TARGETS:
            return True
        i = max(end, i + 1)
    return False


# 剖析单段命令的副作用等级
def _segment_effect(segment: str) -> WorkspaceEffect:
    text = segment.strip()
    if not text:
        return WorkspaceEffect.NONE
    if _has_file_redirect(text):
        return WorkspaceEffect.DEFINITE
    head, sub, tokens = _extract_head(text)
    if not head:
        return WorkspaceEffect.POSSIBLE
    if head == "sed":
        # sed 无 -i 为纯流编辑（读），带 -i 原地改写文件
        return WorkspaceEffect.DEFINITE if any(
            t.startswith("-i") for t in tokens[1:]
        ) else WorkspaceEffect.NONE
    if head == "git":
        if sub in _GIT_WRITE_SUBS:
            return WorkspaceEffect.DEFINITE
        if sub in _GIT_READ_SUBS:
            return WorkspaceEffect.NONE
        return WorkspaceEffect.POSSIBLE
    if head in _JS_PKG_HEADS:
        return WorkspaceEffect.DEFINITE if sub in _JS_WRITE_SUBS else WorkspaceEffect.POSSIBLE
    if head in _PY_PKG_HEADS:
        return WorkspaceEffect.DEFINITE if sub in _PY_WRITE_SUBS else WorkspaceEffect.POSSIBLE
    if head in _WRITE_HEADS:
        return WorkspaceEffect.DEFINITE
    if head in _READ_HEADS:
        return WorkspaceEffect.NONE
    return WorkspaceEffect.POSSIBLE


# 剖析整条命令：分段各自判定后按最强副作用归并
def profile_shell_effect(command: str | None) -> WorkspaceEffect:
    """返回整条 shell 命令的 WorkspaceEffect。

    归并规则：任一段 DEFINITE → DEFINITE；否则任一段 POSSIBLE → POSSIBLE；
    全部段 NONE → NONE。无法解析（None/空串/残缺）时保守返回 POSSIBLE。
    """
    if not isinstance(command, str) or not command.strip():
        return WorkspaceEffect.POSSIBLE
    effects = [_segment_effect(seg) for seg in _split_segments(command)]
    if any(e is WorkspaceEffect.DEFINITE for e in effects):
        return WorkspaceEffect.DEFINITE
    if any(e is WorkspaceEffect.POSSIBLE for e in effects):
        return WorkspaceEffect.POSSIBLE
    return WorkspaceEffect.NONE


# WorkspaceEffect → RetrySafety 的确定性映射（bash 专用）
def retry_safety_for_effect(effect: WorkspaceEffect) -> RetrySafety:
    """NONE=SAFE（纯读可重试）；DEFINITE=UNSAFE（非幂等，重放有累积风险）；
    POSSIBLE=UNKNOWN（无法判断）。"""
    if effect is WorkspaceEffect.NONE:
        return RetrySafety.SAFE
    if effect is WorkspaceEffect.DEFINITE:
        return RetrySafety.UNSAFE
    return RetrySafety.UNKNOWN


__all__ = [
    "VERIFICATION_HINTS",
    "is_verification_command",
    "profile_shell_effect",
    "retry_safety_for_effect",
]
