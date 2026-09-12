"""
追踪文件写入器。

职责：按运行标识保存模型追踪 JSONL，并提供记录查询能力。
架构位置：位于可观测性基础设施层，接收核心运行事实并提供持久化、广播或复盘能力。
主要流程：确保目录存在，追加序列化记录；读取时跳过损坏行并返回可诊断数据。
"""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path

from kama_claude.core.trace.record import TraceRecord


class TraceWriter:
    """trace 记录写入器：通过异步队列把 TraceRecord 非阻塞地落到文件，避免阻塞调用方。"""

    # 初始化 TraceWriter；写入目标文件路径在 start() 前不会创建
    def __init__(self, path: Path) -> None:
        self._path = path
        self._queue: asyncio.Queue[TraceRecord] = asyncio.Queue()
        self._task: asyncio.Task[None] | None = None

    # 创建目录、启动后台 drain task
    async def start(self) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._task = asyncio.create_task(self._drain())

    # 等待队列清空后取消 drain task
    async def stop(self) -> None:
        await self._queue.join()
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass

    # 非阻塞地将 record 放入写入队列
    def emit(self, record: TraceRecord) -> None:
        self._queue.put_nowait(record)

    # 持续从队列读取 record 并追加写入文件
    async def _drain(self) -> None:
        # encoding 必须显式 UTF-8：Windows 默认 cp936 会让含非 GBK 字符的记录直接抛
        # UnicodeEncodeError，drain task 死亡后 stop() 的 queue.join() 永久阻塞
        with open(self._path, "a", encoding="utf-8") as f:
            while True:
                record = await self._queue.get()
                try:
                    f.write(record.model_dump_json() + "\n")
                    f.flush()
                except (OSError, ValueError):
                    logging.getLogger(__name__).exception(
                        "trace writer: failed to persist record"
                    )
                finally:
                    self._queue.task_done()

