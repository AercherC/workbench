"""
文件状态判定评分器。

职责：检查 workspace 中某文件是否存在、是否包含/不含指定文本。
架构位置：位于 Eval 评分层。
主要流程：读取 env.workspace/config.path，按 config 校验存在性与内容。
"""

from __future__ import annotations

from evals.kama_eval.environment.base import TrialEnvironment
from evals.kama_eval.graders.base import Grader, GradingContext
from evals.kama_eval.schema import AgentRunArtifact, GraderResult


class FileStateGrader(Grader):
    """校验 workspace 内文件存在性与内容。

    校验模式（互斥使用，按优先级）：
    - equals: 严格字符串相等（不隐式 strip；用于业务上"最终内容必须长这样"的硬性契约）
    - contains / must_not_contain: 子串校验（用于宽松存在性校验）
    - absent: 文件必须不存在（用于"被拒绝的操作不得产生文件"的负向断言，如权限拒绝轨迹）
    """

    def grade(
        self, artifact: AgentRunArtifact, env: TrialEnvironment, ctx: GradingContext
    ) -> GraderResult:
        cfg = self.spec.config
        rel = cfg.get("path")
        if not rel:
            return self._result(False, "file_state 未配置 path")
        target = env.workspace / rel
        if cfg.get("absent") is True:
            if target.is_file():
                return self._result(False, f"文件不应存在但已创建: {rel}")
            return self._result(True, f"文件 {rel} 不存在（符合预期）")
        if not target.is_file():
            return self._result(False, f"文件不存在: {rel}")
        content = target.read_text(encoding="utf-8", errors="replace")
        if "equals" in cfg:
            expected = cfg["equals"]
            if content != expected:
                return self._result(
                    False,
                    f"文件 {rel} 不等于期望内容",
                    {"expected": expected, "actual": content},
                )
            return self._result(True, f"文件 {rel} 精确匹配 equals")
        if "contains" in cfg and cfg["contains"] not in content:
            return self._result(False, f"文件未包含 {cfg['contains']!r}")
        if "must_not_contain" in cfg and cfg["must_not_contain"] in content:
            return self._result(False, f"文件包含禁止文本 {cfg['must_not_contain']!r}")
        return self._result(True, f"文件 {rel} 状态符合预期")
