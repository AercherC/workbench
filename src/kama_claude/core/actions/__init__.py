"""
动作语义层（Action Semantics Layer，Phase 3）包入口。

模块布局（方案 §5）：
- semantics.py：ActionKind / WorkspaceEffect / RetrySafety / ActionSemantics / profile_action
- shell.py：bash 命令剖析（只读/写盘命令表、重定向置信规则、VERIFICATION_HINTS）
- tracker.py：ActionSemanticsTracker（严格链 + signature 历史 + mutate→verify，只记录）
- snapshot.py：SemanticsSnapshot / SemanticsSnapshotEvent（旁路事件，只观测不参与决策）

导入方向铁律：core/events/* → core/actions/* 单向；本包不 import core/events。
"""

from kama_claude.core.actions.model import (
    ActionKind,
    ActionSemantics,
    RetrySafety,
    WorkspaceEffect,
)
from kama_claude.core.actions.semantics import profile_action
from kama_claude.core.actions.snapshot import (
    FailureSignature,
    SemanticsSnapshot,
    SemanticsSnapshotEvent,
)
from kama_claude.core.actions.tracker import ActionSemanticsTracker

__all__ = [
    "ActionKind",
    "ActionSemantics",
    "ActionSemanticsTracker",
    "FailureSignature",
    "RetrySafety",
    "SemanticsSnapshot",
    "SemanticsSnapshotEvent",
    "WorkspaceEffect",
    "profile_action",
]
