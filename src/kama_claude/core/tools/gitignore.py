"""
gitignore 匹配过滤器（T4：grep/glob 尊重 .gitignore）。

职责：解析工作区根（及子目录）的 .gitignore，供遍历类工具剪枝目录与过滤文件，
对齐 Claude Code（ripgrep 随仓库 ignore）/ OpenCode 的行为。
架构位置：位于 Agent 能力执行层的纯函数支撑模块，不注册为工具。

语义为 gitignore 的保守子集（覆盖常见形态，未知形态宁可漏忽略也不误伤源文件）：
- `#` 注释与空行跳过；`!` 否定（最后一次匹配生效，git 同款）；
- 尾随 `/` → 目录独占；含 `/`（非尾随）→ 锚定到所在 .gitignore 目录，否则按
  basename 在任意深度匹配；
- `**` 支持规范位：前导 `**/`（任意深度前缀）、中部 `/**/`（零或多层目录）、
  尾部 `/**`（其下一切）；其余 `*`/`?` 不跨 `/`；
- 目录被忽略时其下全部内容随之忽略（祖先目录先行判定）。
另剪枝一组"永不作为源码"的生成物/虚拟环境/IDE 目录，免依赖 .gitignore 齐全。
"""

from __future__ import annotations

import re
from pathlib import Path, PurePosixPath

# 始终剪枝的目录：生成物缓存 / 虚拟环境 / IDE 元数据——任何工作区里都不该被检索
_ALWAYS_SKIP_DIRS = frozenset({
    ".git", "node_modules", "__pycache__", ".venv", "venv",
    ".mypy_cache", ".ruff_cache", ".pytest_cache", ".tox",
    ".idea", ".vscode",
})

# 单个作用域可承载的规则数上限（防异常仓库超大 .gitignore 拖垮匹配）
_MAX_RULES = 1000


# 通配符段翻译：* 与 ? 不跨目录段，[...] 字符类透传（[!x] → [^x]）
def _translate_wildcards(seg: str) -> str:
    out = ""
    i = 0
    while i < len(seg):
        c = seg[i]
        if c == "*":
            out += "[^/]*"
        elif c == "?":
            out += "[^/]"
        elif c == "[":
            close = seg.find("]", i + 1)
            if close == -1:
                out += re.escape(c)
                i += 1
                continue
            body = seg[i + 1 : close]
            if body.startswith("!"):
                body = "^" + body[1:]
            out += "[" + body + "]"
            i = close + 1
            continue
        else:
            out += re.escape(c)
        i += 1
    return out


class _Rule:
    """单条 .gitignore 规则：编译后的正则 + 否定/目录/锚定标记。"""

    # 编译一条规则；模式无法编译时降级为字面量匹配（宁可漏忽略不报错）
    def __init__(self, raw: str) -> None:
        self.negated = raw.startswith("!")
        if self.negated:
            raw = raw[1:]
        self.dir_only = raw.endswith("/")
        if self.dir_only:
            raw = raw[:-1]
        self.anchored = "/" in raw
        self.regex = self._compile(raw)

    # 把 gitignore 模式翻译为 fullmatch 用的正则（相对作用域目录的路径或 basename）
    @staticmethod
    def _compile(pat: str) -> re.Pattern[str]:
        pat = pat.lstrip("/")
        suffix_any = pat.endswith("/**")
        if suffix_any:
            pat = pat[:-3]
        tokens = re.split(r"(\*\*)", pat)
        regex = ""
        for i, tok in enumerate(tokens):
            if tok == "**":
                prev_slash = regex.endswith("/")
                next_tok = tokens[i + 1] if i + 1 < len(tokens) else ""
                if prev_slash and next_tok.startswith("/"):
                    # 中部 /**/ ：保留前导斜杠（a/ + 零或多层目录 + b），吞掉后续一侧的 /
                    regex += "(?:[^/]+/)*"
                    tokens[i + 1] = next_tok[1:]
                elif prev_slash:
                    # 尾部 **（前导斜杠在 pattern 内）：其下一切
                    regex += ".*"
                else:
                    # 前导 **/ （或紧跟非斜杠）：任意深度前缀，吞掉后续的 /
                    if next_tok.startswith("/"):
                        tokens[i + 1] = next_tok[1:]
                    regex += "(?:[^/]+/)*"
            else:
                regex += _translate_wildcards(tok)
        if suffix_any:
            regex += "/.*"
        try:
            return re.compile(regex)
        except re.error:
            return re.compile(re.escape(pat))


class _Scope:
    """一个 .gitignore 文件的作用域：其所在目录前缀（相对根，根为空串）+ 规则列表。"""

    # 读取并编译一个 .gitignore；不可读时为空作用域
    # 注意 prefix 用 str：PurePosixPath() 会归一化成 "."，污染 startswith 判定
    def __init__(self, prefix: str, path: Path) -> None:
        self.prefix = prefix
        self.rules: list[_Rule] = []
        try:
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            return
        for line in lines[:_MAX_RULES]:
            stripped = line.rstrip()
            if not stripped or stripped.startswith("#"):
                continue
            self.rules.append(_Rule(stripped.lstrip()))


class GitIgnoreFilter:
    """以一个根目录为作用域顶的 .gitignore 过滤器；walk 剪枝与文件判定共用。"""

    # 加载根目录及其直接子目录中的 .gitignore（两级加载覆盖绝大多数仓库布局，
    # 更深层的 .gitignore 属罕见形态，保守子集明确不支持）
    def __init__(self, root: Path) -> None:
        self._root = root
        self._scopes: list[_Scope] = []
        root_ig = root / ".gitignore"
        if root_ig.is_file():
            self._scopes.append(_Scope("", root_ig))
        try:
            for child in sorted(root.iterdir()):
                if child.is_dir() and child.name not in _ALWAYS_SKIP_DIRS:
                    sub_ig = child / ".gitignore"
                    if sub_ig.is_file():
                        self._scopes.append(_Scope(child.name, sub_ig))
        except OSError:
            pass

    # os.walk 剪枝：返回目录名是否应跳过（常驻剪枝表 + 各作用域规则）
    def skip_dir(self, dirpath: Path, name: str) -> bool:
        if name in _ALWAYS_SKIP_DIRS:
            return True
        rel = self._rel(dirpath / name)
        return rel is not None and self._is_ignored(rel, is_dir=True)

    # 判定一个文件是否被忽略（常驻剪枝表命中即忽略；祖先目录命中即忽略；根外路径不过滤）
    def is_ignored_file(self, path: Path) -> bool:
        rel = self._rel(path)
        if rel is None:
            return False
        if any(part in _ALWAYS_SKIP_DIRS for part in rel.parts):
            return True
        return self._is_ignored(rel, is_dir=False)

    # 路径相对根的 POSIX 化；根外路径返回 None（调用方不过滤）
    def _rel(self, path: Path) -> PurePosixPath | None:
        try:
            return PurePosixPath(path.relative_to(self._root).as_posix())
        except ValueError:
            return None

    # 核心匹配：祖先目录先判（目录忽略→其下全忽略），再判路径本身；最后匹配生效
    def _is_ignored(self, rel: PurePosixPath, *, is_dir: bool) -> bool:
        parts = rel.parts
        for depth in range(1, len(parts)):
            if self._match(PurePosixPath(*parts[:depth]), True):
                return True
        return self._match(rel, is_dir)

    # 在所有适用的作用域里按规则顺序匹配（最后一次匹配的结果为准）
    def _match(self, rel: PurePosixPath, is_dir: bool) -> bool:
        rel_str = rel.as_posix()
        basename = rel.name
        ignored = False
        for scope in self._scopes:
            prefix = scope.prefix
            if prefix and not rel_str.startswith(prefix + "/"):
                continue
            within = rel_str[len(prefix) + 1 :] if prefix else rel_str
            for rule in scope.rules:
                if rule.dir_only and not is_dir:
                    continue
                target = within if rule.anchored else basename
                if rule.regex.fullmatch(target):
                    ignored = not rule.negated
        return ignored


__all__ = ["GitIgnoreFilter"]
