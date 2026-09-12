"""
会话文件存储。

职责：管理 meta.json、thread.jsonl、notes 和 runs 目录，是多轮对话的持久化边界。
架构位置：位于会话领域层，上接 IPC 会话命令，下接 AgentRunner 与本地会话存储。
主要流程：按会话读写元数据和消息，恢复时清理无效工具尾部，压缩时备份旧 thread。
"""

from __future__ import annotations

import json
import logging
import shutil
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from kama_claude.core.session.model import Session

logger = logging.getLogger(__name__)

MessageContent = str | list[dict[str, Any]]


# 返回当前 UTC 时间的 ISO 8601 字符串
def _now() -> str:
    return datetime.now(UTC).isoformat()


class SessionStore:
    # 初始化 session 文件存储根目录
    """负责会话元数据、消息、笔记和运行目录的文件存储。"""

    def __init__(self, root: Path) -> None:
        self._root = root.expanduser()
        self._root.mkdir(parents=True, exist_ok=True)

    # 返回指定 session 的目录路径
    def session_dir(self, sid: str) -> Path:
        return self._root / sid

    # 返回指定 session 下的 runs 目录路径
    def runs_dir(self, sid: str) -> Path:
        return self.session_dir(sid) / "runs"

    # 删除指定会话的全部本地文件；仅由已在内存中校验过 session_id 的管理器调用。
    def delete_session(self, sid: str) -> None:
        path = self.session_dir(sid)
        if path.is_dir():
            shutil.rmtree(path)

    # 将 session meta 写入 meta.json
    def write_meta(self, session: Session) -> None:
        path = self.session_dir(session.id)
        path.mkdir(parents=True, exist_ok=True)
        (path / "meta.json").write_text(
            json.dumps(session.to_dict(), ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )

    # 从 meta.json 读取 session meta
    def read_meta(self, sid: str) -> Session:
        data = json.loads((self.session_dir(sid) / "meta.json").read_text(encoding="utf-8"))
        return Session.from_dict(data)

    # 探测会话是否已经产生过对话记录，返回三元值以区分"确认没有"与"无法判定"：
    #   True  —— thread.jsonl 中存在至少一条 user/assistant 消息
    #   False —— 确认没有任何对话记录（文件缺失、为空，或整行均为无效行）
    #   None  —— 读取失败，无法判定；调用方须保守处理（不隐藏、不删除）
    # 逐行短路，命中首条有效消息即返回，避免为了判断而读取整份 thread。
    def has_conversation(self, sid: str) -> bool | None:
        path = self.session_dir(sid) / "thread.jsonl"
        if not path.is_file():
            return False
        try:
            with path.open(encoding="utf-8") as f:
                for line in f:
                    if not line.strip():
                        continue
                    try:
                        row = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if isinstance(row, dict) and row.get("role") in ("user", "assistant"):
                        return True
        except (OSError, ValueError):
            # ValueError：thread.jsonl 含非法 UTF-8 时迭代抛 UnicodeDecodeError，与 OSError
            # 同样按"无法判定"保守处理，避免炸掉 list_sessions / purge_empty_sessions
            logger.warning("cannot probe session thread sid=%s", sid, exc_info=True)
            return None
        return False

    # 枚举所有可恢复会话，忽略缺失或损坏的元数据，并按最近更新时间倒序返回。
    # 只有真正产生过对话记录的会话才会出现：新建后从未聊过的空会话不进入历史列表。
    def list_sessions(self) -> list[Session]:
        sessions: list[Session] = []
        for session_path in self._root.glob("sess-*"):
            if not session_path.is_dir() or not (session_path / "meta.json").is_file():
                continue
            if self.has_conversation(session_path.name) is False:
                logger.info("skip empty session id=%s", session_path.name)
                continue
            try:
                sessions.append(self.read_meta(session_path.name))
            except (OSError, KeyError, TypeError, ValueError, json.JSONDecodeError):
                logger.warning("skip broken session meta path=%s", session_path / "meta.json")
        return sorted(sessions, key=lambda item: item.updated_at, reverse=True)

    # 删除没有任何对话记录的空会话目录，返回被删除的 session id 列表。
    # 覆盖"只写了 meta.json 却没有 thread"的历史残留；无法判定时保守保留，绝不误删。
    def purge_empty_sessions(self) -> list[str]:
        removed: list[str] = []
        for session_path in self._root.glob("sess-*"):
            if not session_path.is_dir():
                continue
            if self.has_conversation(session_path.name) is not False:
                continue
            try:
                shutil.rmtree(session_path)
            except OSError:
                logger.warning("cannot purge empty session id=%s", session_path.name, exc_info=True)
                continue
            removed.append(session_path.name)
        return removed

    # 追加一条 Anthropic API 消息到 thread.jsonl
    def append_message(
        self,
        sid: str,
        role: str,
        content: MessageContent,
        run_id: str | None = None,
    ) -> None:
        row: dict[str, Any] = {"ts": _now(), "role": role, "content": content}
        if run_id is not None:
            row["run_id"] = run_id
        path = self.session_dir(sid)
        path.mkdir(parents=True, exist_ok=True)
        with (path / "thread.jsonl").open("a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")

    # 批量追加一次 run 新产生的消息到 thread.jsonl
    def append_messages(
        self,
        sid: str,
        messages: list[dict[str, Any]],
        run_id: str,
    ) -> None:
        for msg in messages:
            self.append_message(
                sid,
                role=str(msg["role"]),
                content=msg["content"],
                run_id=run_id,
            )

    # 读取完整 thread 并返回可直接传给 Anthropic 的 messages
    def read_messages(self, sid: str) -> list[dict[str, Any]]:
        path = self.session_dir(sid) / "thread.jsonl"
        if not path.exists():
            return []

        messages: list[dict[str, Any]] = []
        for line_no, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
            if not line:
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                logger.warning("skip broken thread row sid=%s line=%s", sid, line_no)
                continue
            role = row.get("role")
            if role not in ("user", "assistant"):
                logger.warning(
                    "skip unknown thread role sid=%s line=%s role=%s",
                    sid,
                    line_no,
                    role,
                )
                continue
            messages.append({"role": role, "content": row.get("content", "")})

        messages = self._trim_orphan_tool_use(messages)
        from kama_claude.core.compact.budget import truncate_tool_results
        return truncate_tool_results(messages)

    # 裁掉尾部未配对 tool_use 以及其后的消息，避免 Anthropic messages.invalid
    def _trim_orphan_tool_use(self, messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
        pending: set[str] = set()
        last_balanced = 0
        for idx, msg in enumerate(messages, start=1):
            content = msg.get("content")
            if isinstance(content, list):
                if msg.get("role") == "assistant":
                    for block in content:
                        if block.get("type") == "tool_use":
                            pending.add(str(block.get("id", "")))
                elif msg.get("role") == "user":
                    for block in content:
                        if block.get("type") == "tool_result":
                            pending.discard(str(block.get("tool_use_id", "")))
            if not pending:
                last_balanced = idx
        if pending:
            logger.warning("trim orphan tool_use blocks from thread")
            return messages[:last_balanced]
        return messages

    # 将压缩后的消息对覆盖写入 thread.jsonl，原文件备份为 thread_<ts>.jsonl.bak
    def write_compacted(self, sid: str, messages: list[dict[str, Any]]) -> None:
        path = self.session_dir(sid) / "thread.jsonl"
        ts_str = datetime.now(UTC).strftime("%Y%m%d_%H%M%S")
        bak = self.session_dir(sid) / f"thread_{ts_str}.jsonl.bak"
        if path.exists():
            path.rename(bak)
        with path.open("w", encoding="utf-8") as f:
            for msg in messages:
                row: dict[str, Any] = {"ts": _now(), "role": msg["role"], "content": msg["content"]}
                f.write(json.dumps(row, ensure_ascii=False) + "\n")

    # 读取 notes.md 全文，文件不存在时返回空字符串
    def read_notes(self, sid: str) -> str:
        path = self.session_dir(sid) / "notes.md"
        if not path.exists():
            return ""
        return path.read_text(encoding="utf-8")

    # 将一条主动笔记追加到 notes.md
    def append_note(self, sid: str, content: str, run_id: str) -> None:
        path = self.session_dir(sid)
        path.mkdir(parents=True, exist_ok=True)
        with (path / "notes.md").open("a", encoding="utf-8") as f:
            f.write(f"## Note ({_now()}, {run_id})\n{content}\n\n")

