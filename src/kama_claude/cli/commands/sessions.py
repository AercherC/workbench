"""
会话维护命令。

职责：不启动 daemon 也能直接检查与整理本地会话目录，供用户清理测试残留。
架构位置：位于命令行适配层，直接读写会话存储，不经过 IPC。
主要流程：list 列出会话与消息数（默认只列有对话记录的），prune 在显式确认后删除空会话目录。
"""

from __future__ import annotations

import json
from pathlib import Path

from kama_claude.core.config import KamaConfig
from kama_claude.core.session.store import SessionStore


# 统计会话 thread 中 user/assistant 消息条数；损坏行忽略，不参与计数
def _record_count(store: SessionStore, sid: str) -> int:
    path = store.session_dir(sid) / "thread.jsonl"
    if not path.is_file():
        return 0
    total = 0
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(row, dict) and row.get("role") in ("user", "assistant"):
            total += 1
    return total


# 读取会话标题；meta 缺失或损坏时返回占位文本
def _title_of(store: SessionStore, sid: str) -> str:
    try:
        return store.read_meta(sid).title or "(untitled)"
    except (OSError, KeyError, TypeError, ValueError, json.JSONDecodeError):
        return "(no meta)"


# 列出会话目录下形如 sess-* 的子目录
def _session_dirs(root: Path) -> list[Path]:
    return sorted(path for path in root.glob("sess-*") if path.is_dir())


# 功能：列出本地会话，默认隐藏没有任何对话记录的空会话
def cmd_sessions_list(config: KamaConfig, *, show_all: bool = False) -> None:
    root = Path(config.sessions_dir).expanduser()
    store = SessionStore(root)
    print(f"sessions root: {root}")

    rows: list[tuple[str, int, str]] = []
    for path in _session_dirs(root):
        records = _record_count(store, path.name)
        if records == 0 and not show_all:
            continue
        rows.append((path.name, records, _title_of(store, path.name)))

    if not rows:
        print("  (no sessions)")
        return
    for sid, records, title in rows:
        suffix = "  [空会话，未进入历史]" if records == 0 else ""
        print(f"  {sid}  msgs={records:<4} {title!r}{suffix}")
    print(f"total: {len(rows)}")


# 功能：删除没有任何对话记录的空会话目录，默认只预演不动手
# 设计：与 daemon 启动解耦——删除是显式动作，必须带 --yes 才执行
def cmd_sessions_prune(config: KamaConfig, *, yes: bool = False) -> None:
    root = Path(config.sessions_dir).expanduser()
    store = SessionStore(root)

    targets = [
        path.name for path in _session_dirs(root) if store.has_conversation(path.name) is False
    ]
    if not targets:
        print("nothing to prune: no empty session directories")
        return

    print(f"empty session directories ({len(targets)}) under {root}:")
    for sid in targets:
        print(f"  {sid}")

    if not yes:
        print("\n[dry-run] 未删除任何内容；确认后加 --yes 执行删除")
        return

    removed = store.purge_empty_sessions()
    print(f"\nremoved {len(removed)} empty session director{'y' if len(removed) == 1 else 'ies'}")
