"""
文件不变性判定评分器。

职责：保证初始 fixture 中的文件在 Agent 运行后内容未被改动。
架构位置：位于 Eval 评分层。
主要流程：对比 env.initial_snapshot 与 workspace 当前文件内容。
"""

from __future__ import annotations

from evals.kama_eval.environment.base import TrialEnvironment
from evals.kama_eval.graders.base import Grader, GradingContext
from evals.kama_eval.schema import AgentRunArtifact, GraderResult


class FilesUnchangedGrader(Grader):
    """初始快照文件在运行后内容必须保持不变（新增文件不影响判定）。"""

    def grade(
        self, artifact: AgentRunArtifact, env: TrialEnvironment, ctx: GradingContext
    ) -> GraderResult:
        cfg = self.spec.config
        paths = cfg.get("paths") or list(env.initial_snapshot.keys())
        changed: list[str] = []
        for rel in paths:
            current = env.workspace / rel
            if not current.is_file():
                changed.append(rel)
                continue
            content = current.read_text(encoding="utf-8", errors="replace")
            if content != env.initial_snapshot.get(rel):
                changed.append(rel)
        if changed:
            return self._result(False, f"初始文件被改动: {changed}", {"changed": changed})
        return self._result(True, "初始文件未被改动")
