"""单次 run 的取消事实与提交闸门。

取消不是全局调度器的职责；本模块只保存一个 run 内“取消已经权威生效”的事实，
供循环在消息、工具和终态提交前复用同一判断。
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass


@dataclass
class CancellationAuthority:
    """保存单个 run 的取消事实，并阻止取消后的新语义提交。"""

    _accepted: bool = False

    # 接受当前 run 的取消请求；该事实一旦成立就不会回退
    def accept(self) -> None:
        self._accepted = True

    # 观察当前任务是否已有待处理的取消请求，并返回取消是否已权威生效
    def is_accepted(self) -> bool:
        if self._accepted:
            return True
        task = asyncio.current_task()
        if task is not None and task.cancelling() > 0:
            self._accepted = True
        return self._accepted

    # 统一判断当前 run 是否仍允许提交新的语义事实
    def may_commit(self) -> bool:
        return not self.is_accepted()
