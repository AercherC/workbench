"""
会话 IPC 完整流程集成测试。

职责：验证会话 IPC 完整流程的正常路径、错误边界和关键副作用，防止实现变更破坏既有契约。
架构位置：位于测试层，不参与生产运行；用于约束对应模块的公开行为和回归边界。
主要流程：通过夹具或 mock 准备输入，调用被测公开接口，再断言返回值、事件、状态或持久化结果。
"""

from __future__ import annotations

import asyncio
import json
import subprocess


# 发送一条 JSON-RPC 请求并返回响应对象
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


# 功能：验证 daemon 暴露 session.create、session.get_history、session.close 三个 S4 IPC 命令
# 设计：不触发 session.send_message，避免真实 LLM 依赖；只验证 CoreApp handler 注册、协议序列化和 session 状态持久化
async def test_session_create_history_close_over_ipc(
    running_daemon: subprocess.Popen[bytes],
    free_port: int,
) -> None:
    reader, writer = await asyncio.open_connection("127.0.0.1", free_port)

    created = await _send_recv(
        reader,
        writer,
        "session.create",
        {"mode": "chat", "title": "ipc test"},
        req_id="create",
    )
    assert "result" in created, created
    session_id = created["result"]["session_id"]
    assert created["result"]["status"] == "active"

    history = await _send_recv(
        reader,
        writer,
        "session.get_history",
        {"session_id": session_id},
        req_id="history",
    )
    assert history["result"]["messages"] == []

    closed = await _send_recv(
        reader,
        writer,
        "session.close",
        {"session_id": session_id},
        req_id="close",
    )
    assert closed["result"]["status"] == "closed"

    listed = await _send_recv(reader, writer, "session.list", {}, req_id="list")
    listed_ids = {item["session_id"] for item in listed["result"]["sessions"]}
    # 空会话关闭后应彻底丢弃，不能污染历史会话列表。
    assert session_id not in listed_ids

    resumed = await _send_recv(
        reader,
        writer,
        "session.resume",
        {"session_id": session_id},
        req_id="resume",
    )
    assert resumed["result"] == {"session_id": session_id, "status": "active"}

    resumed_history = await _send_recv(
        reader,
        writer,
        "session.get_history",
        {"session_id": session_id},
        req_id="resumed-history",
    )
    assert resumed_history["result"]["messages"] == []

    writer.close()
    await writer.wait_closed()


# 功能：验证 permission.mode.get/set 是 session 级 IPC，且 Full Access 不污染另一个 session
# 设计：同一连接创建两个会话，A 切 Full Access 后分别读取 A/B；不启动 agent，专注协议路由和内存作用域。
async def test_permission_mode_is_session_scoped_over_ipc(
    running_daemon: subprocess.Popen[bytes],
    free_port: int,
) -> None:
    reader, writer = await asyncio.open_connection("127.0.0.1", free_port)

    created_a = await _send_recv(
        reader, writer, "session.create", {"mode": "chat"}, req_id="mode-create-a"
    )
    created_b = await _send_recv(
        reader, writer, "session.create", {"mode": "chat"}, req_id="mode-create-b"
    )
    session_a = created_a["result"]["session_id"]
    session_b = created_b["result"]["session_id"]

    initial = await _send_recv(
        reader,
        writer,
        "permission.mode.get",
        {"session_id": session_a},
        req_id="mode-get-initial",
    )
    assert initial["result"] == {"session_id": session_a, "mode": "ask"}

    changed = await _send_recv(
        reader,
        writer,
        "permission.mode.set",
        {"session_id": session_a, "mode": "full_access"},
        req_id="mode-set",
    )
    assert changed["result"] == {"session_id": session_a, "mode": "full_access"}

    other = await _send_recv(
        reader,
        writer,
        "permission.mode.get",
        {"session_id": session_b},
        req_id="mode-get-other",
    )
    assert other["result"] == {"session_id": session_b, "mode": "ask"}

    closed = await _send_recv(
        reader,
        writer,
        "session.close",
        {"session_id": session_a},
        req_id="mode-close-a",
    )
    assert closed["result"] == {"status": "closed"}

    after_delete = await _send_recv(
        reader,
        writer,
        "permission.mode.get",
        {"session_id": session_a},
        req_id="mode-get-after-delete",
    )
    assert after_delete["result"] == {"session_id": session_a, "mode": "ask"}

    writer.close()
    await writer.wait_closed()
