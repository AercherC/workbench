"""Dream 维护会话的身份、首次保存与旧记录兼容。"""

from __future__ import annotations

from typing import TYPE_CHECKING

from nanobot.session.keys import is_dream_session
from nanobot.session.types import SESSION_TYPE_KEY, SessionType, SessionTypes

if TYPE_CHECKING:
    from nanobot.session.manager import SessionManager
    from nanobot.session.sqlite_store import SqliteSessionStore

DREAM = SessionType("dream", needs_handle=False, public_history=False)


def initialize_dream_sessions(store: SqliteSessionStore, types: SessionTypes) -> None:
    """启动时归类旧专属命名空间；不覆盖用户或其他所有者声明的类型。"""
    types.register(DREAM)
    # 只读写元数据，保留审计正文、时间与归档游标；不在历史查询时做迁移。
    with store.transaction():
        for row in store.list_metadata():
            if is_dream_session(row["key"]) and SESSION_TYPE_KEY not in row["metadata"]:
                store.update_metadata(row["key"], {SESSION_TYPE_KEY: DREAM.name})


async def prepare_dream_session(sessions: SessionManager, key: str) -> None:
    """在维护提示首次持久化前声明私有身份，保留完整审计记录。"""
    await sessions.state.open_with_metadata(key, {SESSION_TYPE_KEY: DREAM.name})
