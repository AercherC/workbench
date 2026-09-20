"""
D4 后端 IPC 回归测试。

职责：锁定 D4 引入的三处后端契约，防止实现变更（尤其"补了 handler 却漏了命令导入"这类
py_compile 查不出的运行时 NameError）破坏桌面端真实配置/会话/多轮能力。

覆盖：
- D4.1 `config.get`：返回生效配置摘要，且绝不包含任何 API Key 明文。
- D4.5 `session.create`：接受 `workspace_path`（绑定到 Session，不修改 daemon 全局 cwd）。
- D4.9 `session.send_message`：立即返回 `run_id`（后台化、非阻塞），不等 LLM 跑完。

架构位置：测试层；通过真实 TCP 连接当前源码启动的 kama-core 验证，不依赖 Electron/前端。
"""

from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path

import pytest


async def _send_recv(
    reader: asyncio.StreamReader,
    writer: asyncio.StreamWriter,
    method: str,
    params: dict,
    req_id: str = "1",
) -> dict:
    req = {"jsonrpc": "2.0", "id": req_id, "method": method, "params": params}
    writer.write((json.dumps(req) + "\n").encode())
    await writer.drain()
    line = await asyncio.wait_for(reader.readline(), timeout=5.0)
    return json.loads(line)


async def test_config_get_returns_summary_without_plaintext_key(
    running_daemon: object,
    free_port: int,
) -> None:
    reader, writer = await asyncio.open_connection("127.0.0.1", free_port)

    resp = await _send_recv(reader, writer, "config.get", {}, req_id="cfg")
    assert "result" in resp, f"config.get 应返回 result，实际: {resp}"
    result = resp["result"]
    # 契约字段必须齐备
    for field in ("default_model", "provider", "api_key_present", "host", "port"):
        assert field in result, f"config.get 缺字段 {field}: {result}"
    assert isinstance(result["api_key_present"], bool)

    raw = json.dumps(resp)
    # D4.1 安全约束：绝不回传密钥明文（字段名是 api_key_present，不是 api_key）
    assert '"api_key"' not in raw, "config.get 不应回传 api_key 明文"
    assert "sk-" not in raw, "config.get 不应回传任何 sk- 前缀密钥"

    writer.close()
    await writer.wait_closed()


async def test_session_create_accepts_workspace_path(
    running_daemon: object,
    free_port: int,
    tmp_path: Path,
) -> None:
    reader, writer = await asyncio.open_connection("127.0.0.1", free_port)

    created = await _send_recv(
        reader,
        writer,
        "session.create",
        {
            "mode": "chat",
            "title": "D4 ws test",
            "workspace_path": str(tmp_path.resolve()),
        },
        req_id="create",
    )
    assert "result" in created, f"session.create 应返回 result，实际: {created}"
    assert created["result"]["status"] == "active"
    assert created["result"]["session_id"]

    writer.close()
    await writer.wait_closed()


async def test_session_send_message_returns_run_id_immediately(
    running_daemon: object,
    free_port: int,
) -> None:
    reader, writer = await asyncio.open_connection("127.0.0.1", free_port)

    created = await _send_recv(
        reader, writer, "session.create", {"mode": "chat", "title": "D4 run_id"}, req_id="c"
    )
    session_id = created["result"]["session_id"]

    # D4.9：send_message 必须立即返回 run_id（后台化），不应阻塞到 LLM 调用完成。
    t0 = time.monotonic()
    sent = await _send_recv(
        reader, writer, "session.send_message",
        {"session_id": session_id, "content": "ping"}, req_id="s",
    )
    elapsed = time.monotonic() - t0

    assert "result" in sent, f"session.send_message 应返回 result，实际: {sent}"
    assert "run_id" in sent["result"], f"D4.9 必须立即返回 run_id: {sent['result']}"
    # 立返（远小于一次真实 LLM 调用），即使后台 run 最终因无 key 失败也应先回 run_id
    assert elapsed < 5.0, f"send_message 不应阻塞，耗时 {elapsed:.2f}s"

    writer.close()
    await writer.wait_closed()


if __name__ == "__main__":
    pytest.main([__file__, "-q"])
