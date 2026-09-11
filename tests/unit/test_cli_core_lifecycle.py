"""CLI `kama core start` 的后台进程回收约束。

职责：锁住「已启动的后台 daemon 必须从 Popen 的回收管辖里摘出去」这一不变量，
      防止 Windows 上解释器退出时打出 WinError 6 的伪 traceback 再次回归。
架构位置：位于测试层。不启动真实 daemon —— 探针函数与 Popen 都被替换为记录用的假对象。
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from kama_claude.cli.commands import core as core_cmd
from kama_claude.core.config import KamaConfig


# 记录调用方对子进程做了什么，但不真的创建进程
class _FakePopen:
    instances: list[_FakePopen] = []

    def __init__(self, *args: object, **kwargs: object) -> None:
        self.pid = 424_242
        self.returncode: int | None = None
        self.args = args
        self.kwargs = kwargs
        _FakePopen.instances.append(self)


@pytest.fixture(autouse=True)
def _reset_fake_popen() -> Iterator[None]:
    _FakePopen.instances = []
    yield
    _FakePopen.instances = []


# 让「是否已在运行」的探测始终失败，从而强迫 cmd_core_start 走派生分支
async def _always_refused(config: KamaConfig) -> None:
    raise ConnectionRefusedError("probe: daemon not up yet")


# 不走真实轮询（否则会去连真端口）
def _ready_immediately(config: KamaConfig, timeout_s: float = 10.0) -> bool:
    return True


def test_background_daemon_is_disowned_from_popen_reaping(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """cmd_core_start 派生 daemon 后必须把该 Popen 标记为「不认领」。

    背景：本函数不会 wait 子进程，Popen 对象最终由 GC 回收，其 __del__ 会调用
    _WaitForSingleObject(self._handle, 0) 去 poll 那个进程句柄。到了解释器 shutdown
    阶段该句柄可能已失效，于是在终端打出：

        Exception ignored in: <function Popen.__del__ ...>
        OSError: [WinError 6] 句柄无效。

    异常被忽略、daemon 其实已经正常起来并写好了 pid，但用户会把它当成"启动失败"。
    修复前在 Windows 上 5/5 复现；returncode 一旦非 None，_internal_poll 立即返回、
    不再触碰句柄，也不会被塞进 subprocess._active 让 atexit 再 poll 一次。
    """
    monkeypatch.setattr(core_cmd, "_ping_check", _always_refused)
    monkeypatch.setattr(core_cmd, "_wait_until_ready", _ready_immediately)
    monkeypatch.setattr(core_cmd.subprocess, "Popen", _FakePopen)
    monkeypatch.setattr(core_cmd, "_PID_FILE", tmp_path / "kama-core.pid")
    monkeypatch.setattr(core_cmd, "_STARTUP_LOG", tmp_path / "startup.log")

    core_cmd.cmd_core_start(KamaConfig())

    assert len(_FakePopen.instances) == 1, "派生分支应且只应创建一个后台进程"
    proc = _FakePopen.instances[0]

    assert proc.returncode is not None, (
        "后台 daemon 未被摘出 Popen 回收管辖：解释器退出时会去 poll 已失效的进程句柄，"
        "在 Windows 上打出 'OSError: [WinError 6] 句柄无效' 的伪 traceback"
    )

    # 摘出回收管辖不得影响 pid 落盘 —— kama core stop 依赖它找到进程
    assert (tmp_path / "kama-core.pid").read_text(encoding="utf-8").strip() == str(proc.pid)


# ---------- kama-core 入口防呆：带参数必须拒绝并指路 ----------


def test_kama_core_rejects_extra_args(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """`kama-core stop` 这类误用曾经被静默忽略、照常尝试启动 —— 端口被占时只打
    "core already running"，用户会当成 "stop 失效"。现在必须显式报错退出。"""
    from kama_claude.core import app as app_mod

    booted = False

    def fake_asyncio_run(coro: object) -> None:  # pragma: no cover - 不应被调用
        nonlocal booted
        booted = True

    monkeypatch.setattr(app_mod.sys, "argv", ["kama-core", "stop"])
    monkeypatch.setattr(app_mod.asyncio, "run", fake_asyncio_run)

    with pytest.raises(SystemExit) as excinfo:
        app_mod.run()

    assert excinfo.value.code == 2
    assert booted is False
    err = capsys.readouterr().err
    assert "kama core start | stop | status" in err


def test_kama_core_without_args_boots_normally(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """无参调用（正常 daemon 启动，含桌面端 spawn 路径）不受防呆影响。"""
    from kama_claude.core import app as app_mod

    monkeypatch.setattr(app_mod.sys, "argv", ["kama-core"])
    monkeypatch.setattr(app_mod.asyncio, "run", lambda coro: None)
    monkeypatch.setattr(app_mod.CoreApp, "run", lambda self: object())  # type: ignore[method-assign]

    app_mod.run()  # 不抛即通过
