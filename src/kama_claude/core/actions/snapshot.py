"""
语义快照事件（Semantics Snapshot Event，Phase 3）。

职责：run 结束时把 ActionSemanticsTracker 的全部记录状态固化为一条旁路事件，
供可观测性记录与 Eval 一致性对账使用。

⚠️ 用途边界（设计拍板，违者即架构回归）：
- 本事件**只服务两件事**——观测记录与 Eval 对账；
- **任何运行时决策路径（loop / runner / permission / Recovery 触发器）不得读取本事件**；
  Recovery 未来消费的是 Tracker 的实时查询接口，不是事件；
- 事件定义放在 core/actions/（语义层的观测产物，不是事件层成员），沿用旁路惯例：
  不进 bus Event 联合、envelope 为 dict 泛型、只在 app.py/runner 接线、不进 WIRE_PROTOCOL.md。
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class FailureSignature(BaseModel):
    """一条 failure signature 的聚合计数：同 (tool, error_class) 在滑窗内出现的次数。"""

    tool: str
    error_class: str
    count: int


class SemanticsSnapshot(BaseModel):
    """单次 run 结束时的语义记录状态（Tracker.snapshot() 的可序列化形态）。"""

    # --- 失败维度：严格链 + signature 历史（两个正交维度，Phase 3 均不设阈值） ---
    strict_failure_streak: int = 0          # 当前严格连续失败次数（任何成功清零）
    max_strict_failure_streak: int = 0      # 本次 run 内严格链峰值
    # 同工具连续失败峰值（与离线 _consecutive_failures 同口径，供对账）
    max_same_tool_failure_streak: int = 0
    total_failures: int = 0                 # 按调用去重后的失败总数
    signatures: list[FailureSignature] = Field(default_factory=list)  # 滑窗内计数（降序）
    signature_window: int = 50              # 滑窗大小（超出淘汰最旧）

    # --- mutate→verify 状态机 ---
    # 超集口径（成功级）：任一 DEFINITE 成功即 dirty（含 bash 高置信写盘）
    dirty: bool = False
    verified_since_mutation: bool = False   # 最近一次 DEFINITE 成功后是否出现过验证成功
    structured_mutations: int = 0           # 结构化写工具成功次数
    shell_definite_mutations: int = 0       # bash 高置信写盘成功次数
    # 结构化口径（尝试级，与离线 trace_analyzer 的 edit_count / verified_after_edit 对齐）
    structured_mutation_attempts: int = 0   # 结构化写工具调用次数（含失败）
    verified_after_structured_mutation: bool | None = None  # 无结构化尝试时 None（不适用）

    # --- 其他记录 ---
    verification_events: int = 0            # 验证动作成功次数（is_verification 且成功）
    retry_safety_counts: dict[str, int] = Field(default_factory=dict)  # RetrySafety 只存储不消费
    finish_notified: bool = False           # loop 终止分支调用点已触达


class SemanticsSnapshotEvent(BaseModel):
    """semantics.snapshot 事件：run 结束时的语义记录旁路信封（用途边界见模块 docstring）。"""

    type: Literal["semantics.snapshot"] = "semantics.snapshot"
    run_id: str
    snapshot: SemanticsSnapshot
    ts: str


__all__ = [
    "FailureSignature",
    "SemanticsSnapshot",
    "SemanticsSnapshotEvent",
]
