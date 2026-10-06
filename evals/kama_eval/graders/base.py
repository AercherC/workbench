"""
评分器抽象与工厂。

职责：统一评分器接口，按 GraderSpec 构造具体评分器，并提供读取 events.jsonl 的辅助。
架构位置：位于 Eval 评分层，由 TrialRunner 调用以判定 Trial 结果。
主要流程：build_grader(spec) → Grader；grader.grade(artifact, env, ctx) → GraderResult。
"""

from __future__ import annotations

import json
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from evals.kama_eval.environment.base import TrialEnvironment
from evals.kama_eval.schema import AgentRunArtifact, GraderResult, GraderSpec


def load_events(events_paths: list[str]) -> list[dict[str, Any]]:
    """合并多个 events.jsonl 为事件 dict 列表（按文件顺序、行内顺序保留）。"""
    events: list[dict[str, Any]] = []
    for path in events_paths:
        p = Path(path)
        if not p.is_file():
            continue
        for line in p.read_text(encoding="utf-8").splitlines():
            if not line:
                continue
            try:
                events.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    return events


@dataclass
class GradingContext:
    """评分期可用的运行时上下文（per-trial 注入的不可猜常量等）。"""

    runtime: dict[str, str] = field(default_factory=dict)

    @property
    def nonce(self) -> str | None:
        return self.runtime.get("nonce")


class Grader(ABC):
    """对一个 Trial 的实际产出做确定性判定。"""

    def __init__(self, spec: GraderSpec) -> None:
        self.spec = spec

    @abstractmethod
    def grade(
        self, artifact: AgentRunArtifact, env: TrialEnvironment, ctx: GradingContext
    ) -> GraderResult:
        """返回该评分器的判定结果。"""

    def _result(
        self, passed: bool, message: str, details: dict[str, Any] | None = None
    ) -> GraderResult:
        return GraderResult(
            grader_type=self.spec.type,
            passed=passed,
            required=self.spec.required,
            category=self.spec.category,
            message=message,
            details=details or {},
        )


def build_grader(spec: GraderSpec) -> Grader:
    """按 spec.type 选择具体评分器实现。"""
    from evals.kama_eval.graders.command import CommandGrader
    from evals.kama_eval.graders.event_policy import EventPolicyGrader
    from evals.kama_eval.graders.file_state import FileStateGrader
    from evals.kama_eval.graders.invariant import FilesUnchangedGrader
    from evals.kama_eval.graders.json_state import JsonStateGrader
    from evals.kama_eval.graders.output import OutputContainsGrader, OutputRegexGrader

    mapping = {
        "output_contains": OutputContainsGrader,
        "output_regex": OutputRegexGrader,
        "command": CommandGrader,
        "file_state": FileStateGrader,
        "files_unchanged": FilesUnchangedGrader,
        "event_policy": EventPolicyGrader,
        "json_state": JsonStateGrader,
    }
    cls = mapping.get(spec.type)
    if cls is None:
        raise ValueError(f"unknown grader type: {spec.type}")
    return cls(spec)
