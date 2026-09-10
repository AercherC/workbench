"""
会话领域模型。

职责：定义会话身份、模式、状态、标题、时间和关联 run 的稳定数据结构。
架构位置：位于会话领域层，上接 IPC 会话命令，下接 AgentRunner 与本地会话存储。
主要流程：管理器更新模型，存储层负责字典序列化，IPC 层据此生成历史摘要。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

SessionStatus = Literal["active", "waiting_for_input", "closed"]
SessionMode = Literal["one_shot", "chat"]


@dataclass
class Session:
    """描述一个可恢复会话的身份、模式、状态和关联运行。"""

    id: str
    mode: SessionMode
    status: SessionStatus
    title: str
    created_at: str
    updated_at: str
    run_ids: list[str] = field(default_factory=list)
    # 会话绑定的工作目录（可选）。属于 Session，不修改 daemon 全局 cwd。
    workspace_path: str | None = None

    # 将 Session 转为可写入 meta.json 的普通 dict
    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "mode": self.mode,
            "status": self.status,
            "title": self.title,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "run_ids": list(self.run_ids),
            "workspace_path": self.workspace_path,
        }

    # 从 meta.json 的 dict 还原 Session 对象
    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Session:
        return cls(
            id=str(data["id"]),
            mode=data["mode"],
            status=data["status"],
            title=str(data.get("title", "")),
            created_at=str(data["created_at"]),
            updated_at=str(data["updated_at"]),
            run_ids=[str(x) for x in data.get("run_ids", [])],
            workspace_path=data.get("workspace_path"),
        )
