"""
JSON 语义判定评分器。

职责：把 workspace 中 JSON 文件解析为 Python 对象后与 config.equals 做语义等值比较（字段顺序无关）。
架构位置：位于 Eval 评分层。
主要流程：读 config.path → json.loads → 与 config.equals 逐键等值比较 → GraderResult。
"""

from __future__ import annotations

import json

from evals.kama_eval.environment.base import TrialEnvironment
from evals.kama_eval.graders.base import Grader, GradingContext
from evals.kama_eval.schema import AgentRunArtifact, GraderResult


class JsonStateGrader(Grader):
    """JSON 内容语义相等判定。

    比较方式是 json.loads 后的 Python 对象与期望 dict 的 == 相等，
    因此字段顺序不同（{"version":1,"name":"kama"} vs {"name":"kama","version":1}）视为等价。
    文件不是合法 JSON 或内容语义不等 → FAIL。
    """

    def grade(
        self, artifact: AgentRunArtifact, env: TrialEnvironment, ctx: GradingContext
    ) -> GraderResult:
        cfg = self.spec.config
        rel = cfg.get("path")
        if not rel:
            return self._result(False, "json_state 未配置 path")
        if "equals" not in cfg:
            return self._result(False, "json_state 未配置 equals")
        expected = cfg["equals"]
        target = env.workspace / rel
        if not target.is_file():
            return self._result(False, f"文件不存在: {rel}")
        try:
            actual = json.loads(target.read_text(encoding="utf-8", errors="replace"))
        except json.JSONDecodeError as exc:
            return self._result(False, f"文件不是合法 JSON: {exc}", {"error": str(exc)})
        if actual != expected:
            return self._result(
                False,
                "JSON 语义不匹配",
                {"expected": expected, "actual": actual},
            )
        return self._result(True, "JSON 语义匹配")
