"""
动作语义层（Action Semantics Layer，Phase 3）包入口。

模块布局（方案 §5）：
- semantics.py：ActionKind / WorkspaceEffect / ActionSemantics / profile_action
- shell.py：bash 验证行为判定（VERIFICATION_HINTS；effect 剖析已按黑盒口径退役）
- tracker.py：ActionSemanticsTracker（严格链 + signature 历史 + mutate→verify，只记录）
- snapshot.py：SemanticsSnapshot / SemanticsSnapshotEvent（旁路事件，只观测不参与决策）

导入方向铁律：core/events/* → core/actions/* 单向；本包不 import core/events。
"""

from kama_claude.core.actions.model import (
    ActionKind,
    ActionSemantics,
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
    "SemanticsSnapshot",
    "SemanticsSnapshotEvent",
    "WorkspaceEffect",
    "profile_action",
]
