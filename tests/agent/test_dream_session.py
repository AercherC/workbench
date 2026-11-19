"""Tests for Dream session key generation and rotation."""

from datetime import datetime, timedelta
from unittest.mock import patch

from nanobot.agent.memory import MemoryStore
from nanobot.session.manager import SessionManager


class TestDreamSessionKey:
    def test_contains_timestamp(self):
        key = MemoryStore.dream_session_key()
        assert key.startswith("dream:")
        ts_part = key.split(":", 1)[1]
        datetime.strptime(ts_part, "%Y%m%d-%H%M%S")

    def test_unique_across_calls(self):
        now = datetime(2026, 5, 28, 10, 0, 0)
        with patch("nanobot.agent.memory.datetime") as mock_dt:
            mock_dt.now.side_effect = [now, now + timedelta(seconds=1)]
            k1 = MemoryStore.dream_session_key()
            k2 = MemoryStore.dream_session_key()

        assert k1 != k2


class TestPruneDreamSessions:
    async def test_keeps_n_most_recent(self, tmp_path):
        manager = SessionManager(tmp_path / "workspace", sessions_root=tmp_path / "runtime")
        keys = [f"dream:20260528-{100000 + i:06d}" for i in range(15)]
        for i, key in enumerate(keys):
            session = manager.get_or_create(key)
            session.updated_at = datetime(2026, 5, 28, 10, 0, i)
            manager.save(session)
        manager.save(manager.get_or_create("telegram:normal"))

        assert await manager.state.prune_dream_sessions(keep=10) == 5
        await manager.state.aclose()

        assert [manager.read_session_snapshot(key) is not None for key in keys] == [False] * 5 + [True] * 10
        assert manager.read_session_snapshot("telegram:normal") is not None

    async def test_leaves_legacy_backup_untouched(self, tmp_path):
        manager = SessionManager(tmp_path / "workspace", sessions_root=tmp_path / "runtime")
        path = manager.sessions_dir / "dream_20260713-095959.jsonl"
        path.write_text('legacy backup', encoding="utf-8")
        await manager.state.prune_dream_sessions(keep=0)
        await manager.state.aclose()
        assert path.read_text(encoding="utf-8") == 'legacy backup'

    async def test_noop_when_under_limit(self, tmp_path):
        manager = SessionManager(tmp_path / "workspace", sessions_root=tmp_path / "runtime")
        for i in range(3):
            manager.save(manager.get_or_create(f"dream:20260528-{100000 + i:06d}"))
        assert await manager.state.prune_dream_sessions(keep=10) == 0
        await manager.state.aclose()
        assert len(manager.list_sessions()) == 3

    async def test_empty_store_noop(self, tmp_path):
        manager = SessionManager(tmp_path / "workspace", sessions_root=tmp_path / "runtime")
        assert await manager.state.prune_dream_sessions(keep=10) == 0
        await manager.state.aclose()
        assert manager.list_sessions() == []

async def _assert_private_audit(manager, key):
    """普通历史入口隐藏维护记录，内部仍可审计原始正文。"""
    import json

    from nanobot.agent.tools.sessions import ReadSessionTool, SearchSessionsTool
    from nanobot.webui.session_list_index import list_webui_sessions

    snapshot = manager.read_session_snapshot(key)
    assert snapshot is not None
    assert snapshot.metadata['session_type'] == 'dream'
    assert snapshot.messages
    assert key not in [row['key'] for row in list_webui_sessions(manager)]
    found = json.loads(await SearchSessionsTool(manager).execute(query='audit-needle'))
    assert key not in [row['session_key'] for row in found['results']]
    assert 'Error: session not found' in await ReadSessionTool(manager).execute(session_key=key)


async def test_manual_dream_identity_precedes_first_model_call(tmp_path):
    """实际命令在模型执行前建立私有身份，完成后仍保留持久审计。"""
    import asyncio
    from unittest.mock import AsyncMock, MagicMock

    from nanobot.agent.loop import AgentLoop
    from nanobot.bus.events import InboundMessage
    from nanobot.bus.queue import MessageBus
    from nanobot.command.builtin import cmd_dream
    from nanobot.command.router import CommandContext
    from nanobot.providers.base import LLMResponse

    provider = MagicMock(aclose=AsyncMock())
    provider.get_default_model.return_value = 'test-model'
    provider.supports_tools = True
    provider.generation = MagicMock(max_tokens=4096)
    manager = SessionManager(tmp_path / 'workspace', sessions_root=tmp_path / 'sessions')
    loop = AgentLoop(bus=MessageBus(), provider=provider, workspace=manager.workspace,
                     session_manager=manager, context_window_tokens=32000)
    loop.context.memory.append_history('audit-needle')

    async def respond(**kwargs):
        key = next(row['key'] for row in manager.list_sessions() if row['key'].startswith('dream:'))
        await _assert_private_audit(manager, key)
        return LLMResponse(content='audit-needle done', finish_reason='stop')

    provider.chat_stream_with_retry = respond
    msg = InboundMessage(channel='cli', sender_id='u', chat_id='direct', content='/dream')
    before = asyncio.all_tasks()
    await cmd_dream(CommandContext(msg=msg, session=None, key=msg.session_key, raw='/dream', args='', loop=loop))
    await asyncio.gather(*(asyncio.all_tasks() - before))
    assert loop.context.memory.get_last_dream_cursor() == 1
    key = next(row['key'] for row in manager.list_sessions() if row['key'].startswith('dream:'))
    await loop.aclose()
    reopened = SessionManager(manager.workspace, sessions_root=tmp_path / 'sessions')
    await _assert_private_audit(reopened, key)


async def test_legacy_dream_identity_on_reopen_preserves_explicit_conversation(tmp_path):
    """旧专属记录补齐类型；显式用户会话和审计正文不被迁移覆盖。"""
    from nanobot.webui.session_list_index import list_webui_sessions

    manager = SessionManager(tmp_path / 'workspace', sessions_root=tmp_path / 'sessions')
    for key in ('dream:20260528-100000', 'websocket:ordinary', 'dream:explicit-user'):
        session = manager.get_or_create(key)
        session.add_message('user', 'audit-needle')
        if key == 'dream:explicit-user':
            session.metadata['session_type'] = 'conversation'
        manager.save(session)
    original = manager.read_session_snapshot('dream:20260528-100000').messages
    reopened = SessionManager(manager.workspace, sessions_root=tmp_path / 'sessions')
    await _assert_private_audit(reopened, 'dream:20260528-100000')
    assert reopened.read_session_snapshot('dream:20260528-100000').messages == original
    assert {row['key'] for row in list_webui_sessions(reopened)} == {'websocket:ordinary', 'dream:explicit-user'}
