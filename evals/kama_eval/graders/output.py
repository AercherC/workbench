"""
输出判定评分器。

职责：检查 Agent 最终答案文本是否包含指定子串或匹配正则。
架构位置：位于 Eval 评分层。
主要流程：拼接所有轮次 outputs，按 config 做包含/正则判定。
"""

from __future__ import annotations

import re

from evals.kama_eval.environment.base import TrialEnvironment
from evals.kama_eval.graders.base import Grader, GradingContext
from evals.kama_eval.schema import AgentRunArtifact, GraderResult

# pattern 中 {{var}} 占位符由 GradingContext.runtime 替换
_PLACEHOLDER_RE = re.compile(r"\{\{(\w+)\}\}")


class OutputContainsGrader(Grader):
    """outputs 必须包含 config 中指定的全部文本（text 或 all）。"""

    def grade(
        self, artifact: AgentRunArtifact, env: TrialEnvironment, ctx: GradingContext
    ) -> GraderResult:
        cfg = self.spec.config
        texts = cfg.get("all") or ([cfg["text"]] if "text" in cfg else [])
        if not texts:
            return self._result(False, "output_contains 未配置 text/all")
        case_insensitive = bool(cfg.get("case_insensitive", False))
        joined = "\n".join(artifact.outputs)
        if case_insensitive:
            joined = joined.lower()
            texts = [t.lower() for t in texts]
        missing = [t for t in texts if t not in joined]
        if missing:
            return self._result(False, f"缺少期望文本: {missing}", {"missing": missing})
        return self._result(True, "outputs 包含全部期望文本")


class OutputRegexGrader(Grader):
    """outputs 必须匹配 config.pattern 正则。

    pattern 支持 {{var}} 占位符（运行时由 GradingContext.runtime 替换）。
    缺失的变量会导致本 grader 返回 FAIL 并在 details 中标注 missing，避免静默误判。

    config.check 控制校验哪一段 outputs：
    - "all"（默认）：把所有轮次输出用 \\n 拼接后整体匹配
    - "last"：只匹配最后一轮输出（多轮 case 里 "最后一轮必须只答 X" 用这个）
    - "any"：任意一轮匹配即 PASS
    """

    def grade(
        self, artifact: AgentRunArtifact, env: TrialEnvironment, ctx: GradingContext
    ) -> GraderResult:
        pattern = self.spec.config.get("pattern")
        if not pattern:
            return self._result(False, "output_regex 未配置 pattern")
        flags = re.IGNORECASE if self.spec.config.get("ignore_case") else 0
        resolved = pattern
        for key, value in ctx.runtime.items():
            resolved = resolved.replace("{{" + key + "}}", re.escape(value))
        missing = _PLACEHOLDER_RE.findall(resolved)
        if missing:
            return self._result(
                False,
                f"output_regex pattern 缺少运行时变量: {missing}",
                {"missing": missing},
            )
        check_mode = self.spec.config.get("check", "all")
        if check_mode == "any":
            for text in artifact.outputs:
                if re.search(resolved, text, flags):
                    return self._result(True, "outputs 匹配正则 (check=any)")
            return self._result(False, "outputs 不匹配正则 (check=any)", {"pattern": resolved})
        targets = artifact.outputs[-1:] if check_mode == "last" else artifact.outputs
        joined = "\n".join(targets) if targets else ""
        if re.search(resolved, joined, flags):
            return self._result(True, f"outputs 匹配正则 (check={check_mode})")
        return self._result(False, "outputs 不匹配正则", {"pattern": resolved, "check": check_mode})
