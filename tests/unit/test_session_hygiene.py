"""会话历史卫生测试：空会话不进历史列表、空目录被自洁。

覆盖三层：
- SessionStore 的内容判定（has_conversation / list_sessions / purge_empty_sessions）
- SessionManager 的"新建不落盘、关闭删空会话"生命周期约定
- IO 异常下的保守行为（不隐藏、不删除），避免误删用户数据
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from kama_claude.cli.commands.sessions import cmd_sessions_list, cmd_sessions_prune
from kama_claude.core.bus.envelope import HandlerError
from kama_claude.core.config import KamaConfig
from kama_claude.core.events.bus import EventBus
from kama_claude.core.session.manager import SESSION_BUSY, SessionManager
from kama_claude.core.session.model import Session
from kama_claude.core.session.store import SessionStore

_TS = "2026-09-10T00:00:00+00:00"


def _session(sid: str, *, mode: str = "chat", updated_at: str = _TS) -> Session:
    """构造一个可直接写入 meta.json 的会话对象。"""
    return Session(
        id=sid,
        mode=mode,  # type: ignore[arg-type]
        status="waiting_for_input",
        title="t",
        created_at=_TS,
        updated_at=updated_at,
    )


def _write_thread(root: Path, sid: str, lines: list[str]) -> None:
    """以原始文本写入 thread.jsonl，便于构造损坏行等边界输入。"""
    path = root / sid
    path.mkdir(parents=True, exist_ok=True)
    (path / "thread.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")


def _msg(role: str, content: str) -> str:
    """序列化为一行 thread.jsonl 记录。"""
    return json.dumps({"ts": _TS, "role": role, "content": content}, ensure_ascii=False)


class _FakeRunner:
    """占位 runner：会话生命周期测试不关心 run 内部行为。"""

    async def run_and_capture(self, goal: str, **kwargs: Any) -> None:
        return None


def _manager(
    store: SessionStore,
    pending_permission_checker: Any = None,
) -> SessionManager:
    return SessionManager(
        store,
        lambda: _FakeRunner(),
        EventBus(),
        pending_permission_checker=pending_permission_checker,
    )  # type: ignore[arg-type]


# 功能：Core 重启后仍有 pending permission 时，恢复的 session 不接受新的用户消息
# 设计：checker 模拟从磁盘重载的审批快照，分别验证 IPC 前置检查和 manager 内部检查都不改写 thread
@pytest.mark.asyncio
async def test_resumed_session_is_busy_while_permission_recovery_is_pending(
    tmp_path: Path,
) -> None:
    store = SessionStore(tmp_path)
    session = _session("sess-pending")
    store.write_meta(session)
    _write_thread(tmp_path, session.id, [_msg("user", "原始请求")])
    manager = _manager(
        store,
        pending_permission_checker=lambda sid: sid == session.id,
    )

    await manager.resume(session.id)

    with pytest.raises(HandlerError) as preflight:
        manager.ensure_message_available(session.id)
    assert preflight.value.code == SESSION_BUSY

    with pytest.raises(HandlerError) as send_error:
        await manager.send_message(session.id, "不应插入的新消息")
    assert send_error.value.code == SESSION_BUSY
    assert store.read_messages(session.id) == [{"role": "user", "content": "原始请求"}]


# --- 1. 历史列表只看"有没有真的聊过" ---------------------------------------


# 功能：只写了 meta.json 却没有 thread（历史残留、旧版本产物）的会话不得进入历史列表
# 设计：直接构造用户当前磁盘上的实际形态，这是本改造要修的核心症状
def test_meta_only_session_not_listed(tmp_path: Path) -> None:
    store = SessionStore(tmp_path)
    store.write_meta(_session("sess-metaonly"))

    assert store.has_conversation("sess-metaonly") is False
    assert store.list_sessions() == []


def test_session_with_user_message_is_listed(tmp_path: Path) -> None:
    store = SessionStore(tmp_path)
    store.write_meta(_session("sess-user"))
    _write_thread(tmp_path, "sess-user", [_msg("user", "你好")])

    assert [s.id for s in store.list_sessions()] == ["sess-user"]


def test_session_with_assistant_message_is_listed(tmp_path: Path) -> None:
    store = SessionStore(tmp_path)
    store.write_meta(_session("sess-assistant"))
    _write_thread(tmp_path, "sess-assistant", [_msg("assistant", "在的")])

    assert [s.id for s in store.list_sessions()] == ["sess-assistant"]


# 功能：空行与 JSON 损坏行都不算对话记录，只有夹杂其中的有效消息才算
def test_blank_and_broken_rows_are_not_records(tmp_path: Path) -> None:
    store = SessionStore(tmp_path)
    store.write_meta(_session("sess-broken"))
    _write_thread(tmp_path, "sess-broken", ["", "{not json", json.dumps({"role": "system"})])

    assert store.has_conversation("sess-broken") is False
    assert store.list_sessions() == []

    _write_thread(tmp_path, "sess-broken", ["{not json", _msg("user", "hi")])
    assert store.has_conversation("sess-broken") is True
    assert [s.id for s in store.list_sessions()] == ["sess-broken"]


def test_directory_without_meta_not_listed(tmp_path: Path) -> None:
    store = SessionStore(tmp_path)
    _write_thread(tmp_path, "sess-orphan", [_msg("user", "hi")])

    assert store.list_sessions() == []


def test_list_sessions_sorted_by_updated_at_desc(tmp_path: Path) -> None:
    store = SessionStore(tmp_path)
    for sid, ts in (("sess-old", "2026-09-01T00:00:00+00:00"), ("sess-new", "2026-09-09T00:00:00+00:00")):
        store.write_meta(_session(sid, updated_at=ts))
        _write_thread(tmp_path, sid, [_msg("user", "hi")])

    assert [s.id for s in store.list_sessions()] == ["sess-new", "sess-old"]


# --- 2. IO 异常时保守处理：既不隐藏也不删除 ---------------------------------


def _break_thread_open(monkeypatch: pytest.MonkeyPatch) -> None:
    """把 Path.open 对 thread.jsonl 的调用替换为抛 OSError，模拟读取失败。"""
    real_open = Path.open

    def _boom(self: Path, *args: Any, **kwargs: Any) -> Any:
        if self.name == "thread.jsonl":
            raise OSError("simulated read failure")
        return real_open(self, *args, **kwargs)

    monkeypatch.setattr(Path, "open", _boom)


# 功能：thread 读取失败时判定为"无法确认"，会话仍出现在历史里，且不被自洁删除
# 设计：宁可多留一条可疑记录，也不能因为一次 IO 抖动删掉用户的真实会话
def test_unreadable_thread_is_kept_and_listed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    store = SessionStore(tmp_path)
    store.write_meta(_session("sess-io"))
    _write_thread(tmp_path, "sess-io", [_msg("user", "hi")])

    _break_thread_open(monkeypatch)

    assert store.has_conversation("sess-io") is None
    assert [s.id for s in store.list_sessions()] == ["sess-io"]
    assert store.purge_empty_sessions() == []
    assert (tmp_path / "sess-io").is_dir()


# --- 3. 空目录自洁 ----------------------------------------------------------


# 功能：只删空目录，保留有记录的会话与"无 meta 但有消息"的半成品会话
def test_purge_removes_only_empty_dirs(tmp_path: Path) -> None:
    store = SessionStore(tmp_path)

    store.write_meta(_session("sess-empty"))
    _write_thread(tmp_path, "sess-empty-orphan", [""])

    store.write_meta(_session("sess-real"))
    _write_thread(tmp_path, "sess-real", [_msg("user", "hi")])
    _write_thread(tmp_path, "sess-half", [_msg("user", "没等到回复")])

    removed = store.purge_empty_sessions()

    assert sorted(removed) == ["sess-empty", "sess-empty-orphan"]
    assert not (tmp_path / "sess-empty").exists()
    assert not (tmp_path / "sess-empty-orphan").exists()
    assert (tmp_path / "sess-real").is_dir()
    assert (tmp_path / "sess-half").is_dir()


def test_purge_is_idempotent(tmp_path: Path) -> None:
    store = SessionStore(tmp_path)
    store.write_meta(_session("sess-empty"))

    assert store.purge_empty_sessions() == ["sess-empty"]
    assert store.purge_empty_sessions() == []


def test_purge_ignores_non_session_entries(tmp_path: Path) -> None:
    store = SessionStore(tmp_path)
    other = tmp_path / "notes.txt"
    other.write_text("keep me", encoding="utf-8")

    assert store.purge_empty_sessions() == []
    assert other.is_file()


# --- 4. SessionManager 生命周期 -------------------------------------------


# 功能：新建会话不得立刻落盘，避免未使用的会话污染历史目录
async def test_create_writes_nothing(tmp_path: Path) -> None:
    store = SessionStore(tmp_path)
    session = await _manager(store).create("chat")

    assert not (tmp_path / session.id).exists()
    assert store.list_sessions() == []


# 功能：从未聊过就被关闭的会话，目录不能残留（覆盖异常退出后遗留 meta 的情形）
async def test_close_removes_never_used_session(tmp_path: Path) -> None:
    store = SessionStore(tmp_path)
    manager = _manager(store)

    session = await manager.create("chat")
    store.write_meta(session)  # 模拟历史残留：目录里只有 meta，没有 thread
    await manager.close(session.id)

    assert not (tmp_path / session.id).exists()


# 功能：resume 不得把"从未聊过"的空会话写进磁盘
# 设计：TUI 断线重连会走 session.resume，若无条件 write_meta 就会留下用户没用过的会话
async def test_resume_does_not_persist_never_used_session(tmp_path: Path) -> None:
    store = SessionStore(tmp_path)
    manager = _manager(store)

    session = await manager.create("chat")
    resumed = await manager.resume(session.id)

    assert resumed.status == "active"
    assert not (tmp_path / session.id).exists()
    assert store.list_sessions() == []


# 功能：已有对话的会话仍能正常从磁盘恢复，元数据照旧更新
async def test_resume_restores_persisted_session(tmp_path: Path) -> None:
    store = SessionStore(tmp_path)
    store.write_meta(_session("sess-old"))
    _write_thread(tmp_path, "sess-old", [_msg("user", "你好")])
    manager = _manager(store)

    resumed = await manager.resume("sess-old")

    assert resumed.id == "sess-old"
    assert resumed.status == "active"
    assert (tmp_path / "sess-old" / "meta.json").is_file()
    assert [s.id for s in store.list_sessions()] == ["sess-old"]


async def test_resume_missing_session_raises(tmp_path: Path) -> None:
    from kama_claude.core.bus.envelope import HandlerError

    with pytest.raises(HandlerError):
        await _manager(SessionStore(tmp_path)).resume("sess-nope")


# 功能：发出第一条消息后，会话才同时出现在磁盘与历史列表中
async def test_session_visible_only_after_first_message(tmp_path: Path) -> None:
    store = SessionStore(tmp_path)
    manager = _manager(store)

    session = await manager.create("chat")
    assert store.list_sessions() == []

    await manager.send_message(session.id, "你好")

    assert [s.id for s in store.list_sessions()] == [session.id]
    assert [s.id for s in manager.list_sessions()] == [session.id]


# 功能：one_shot 会话即使有内容也不进入 chat 历史列表
async def test_one_shot_excluded_from_history(tmp_path: Path) -> None:
    store = SessionStore(tmp_path)
    manager = _manager(store)

    session = await manager.create("one_shot")
    await manager.send_message(session.id, "一次任务")

    assert store.list_sessions() != []
    assert manager.list_sessions() == []


# --- 5. CLI 维护命令 --------------------------------------------------------


def _config_for(tmp_path: Path) -> KamaConfig:
    config = KamaConfig()
    config.sessions_dir = str(tmp_path)
    return config


# 功能：kama sessions list 默认隐藏空会话，--all 时才显示并标注
def test_cli_list_hides_empty_by_default(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    store = SessionStore(tmp_path)
    store.write_meta(_session("sess-empty"))
    store.write_meta(_session("sess-real"))
    _write_thread(tmp_path, "sess-real", [_msg("user", "hi")])

    cmd_sessions_list(_config_for(tmp_path))
    out = capsys.readouterr().out
    assert "sess-real" in out
    assert "sess-empty" not in out

    cmd_sessions_list(_config_for(tmp_path), show_all=True)
    out = capsys.readouterr().out
    assert "sess-empty" in out
    assert "空会话" in out


# 功能：prune 默认只预演，带 --yes 才真正删除
def test_cli_prune_dry_run_then_apply(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    store = SessionStore(tmp_path)
    store.write_meta(_session("sess-empty"))
    store.write_meta(_session("sess-real"))
    _write_thread(tmp_path, "sess-real", [_msg("user", "hi")])

    cmd_sessions_prune(_config_for(tmp_path))
    out = capsys.readouterr().out
    assert "sess-empty" in out
    assert "dry-run" in out
    assert (tmp_path / "sess-empty").is_dir()

    cmd_sessions_prune(_config_for(tmp_path), yes=True)
    out = capsys.readouterr().out
    assert "removed 1" in out
    assert not (tmp_path / "sess-empty").exists()
    assert (tmp_path / "sess-real").is_dir()


def test_cli_prune_noop_when_clean(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    store = SessionStore(tmp_path)
    store.write_meta(_session("sess-real"))
    _write_thread(tmp_path, "sess-real", [_msg("user", "hi")])

    cmd_sessions_prune(_config_for(tmp_path))

    assert "nothing to prune" in capsys.readouterr().out
