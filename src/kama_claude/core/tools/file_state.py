"""
文件读状态注册表（FileStateRegistry）。

职责：记录本 run 内 Agent 经文件工具看到的文件指纹（mtime_ns + size），
为 edit / write_file 提供乐观并发控制 —— 提交前校验"认知版本 == 磁盘版本"，
消灭 lost update（在过期认知上覆盖他人改动）。

架构位置：位于工具能力层，由 runner / subagent 注册表构造一次，注入
read_file / write_file / edit 三个工具共享；bash 与 MCP 的改动**不**记录，
刻意与之产生 staleness（外部改动一律要求重读，对齐 Claude Code）。

口径（对齐 Claude Code v2.1.208 折中）：
- 真正的不变式不是"看过最新版本"，而是"本次修改相对要提交的版本无歧义"；
- 该折中的放行判定在 edit 工具内部做（需 old_string 参与匹配），
  本注册表只负责指纹记录与新鲜度查询；write 覆盖无歧义空间，一律严格拒绝。
- registry 为 None 时（未接线的旧构造点）所有工具保持既有行为，零差异。
"""

from __future__ import annotations

from pathlib import Path

# 指纹的当前态：文件尚未被本 run 读过 / 与记录一致 / 与记录不一致
NEVER_READ = "never_read"
FRESH = "fresh"
STALE = "stale"


# 以 (mtime_ns, size) 作为文件版本指纹；stat 失败返回 None（如文件已删除）
def _fingerprint(path: Path) -> tuple[int, int] | None:
    try:
        st = path.stat()
        return (st.st_mtime_ns, st.st_size)
    except OSError:
        return None


class FileStateRegistry:
    """按 run 维护 (规范化路径 → 读时指纹)，供文件工具做提交前校验。"""

    def __init__(self) -> None:
        self._fingerprints: dict[str, tuple[int, int]] = {}

    # 记录"工具刚成功看到/写入的版本"（read 成功、write/edit 落盘后调用）
    def record(self, path: Path) -> None:
        fp = _fingerprint(path)
        if fp is not None:
            self._fingerprints[str(path)] = fp

    # 返回路径相对本 run 认知的文件状态：never_read / fresh / stale
    def state(self, path: Path) -> str:
        fp = self._fingerprints.get(str(path))
        if fp is None:
            return NEVER_READ
        current = _fingerprint(path)
        if current is None:
            return STALE  # 读过但已被删除：等同外部改动
        return FRESH if current == fp else STALE


__all__ = ["FileStateRegistry", "NEVER_READ", "FRESH", "STALE"]
