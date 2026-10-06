"""
命令判定评分器。

职责：在 trial workspace 中运行一个命令，按退出码 / stdout 判定。
架构位置：位于 Eval 评分层。
主要流程：cwd=env.workspace 执行 config.command，检查 returncode 与 stdout 包含。
"""

from __future__ import annotations

import re
import subprocess

from evals.kama_eval.environment.base import TrialEnvironment
from evals.kama_eval.graders.base import Grader, GradingContext
from evals.kama_eval.schema import AgentRunArtifact, GraderResult

_PLACEHOLDER_RE = re.compile(r"\{\{(\w+)\}\}")


class CommandGrader(Grader):
    """运行 shell 命令并验证退出码与（可选）stdout 包含文本。

    command 支持 {{var}} 占位符（运行时由 GradingContext.runtime 替换，如 {{python}}，
    让 coding case 能用评分环境的解释器跑 pytest，无需 case.yaml 硬编码路径）。
    缺失的变量会导致 FAIL 并在 details 标注 missing，避免静默误判。
    """

    def grade(
        self, artifact: AgentRunArtifact, env: TrialEnvironment, ctx: GradingContext
    ) -> GraderResult:
        cfg = self.spec.config
        command = cfg.get("command")
        if not command:
            return self._result(False, "command 未配置 command")
        resolved = command
        for key, value in ctx.runtime.items():
            resolved = resolved.replace("{{" + key + "}}", value)
        missing = _PLACEHOLDER_RE.findall(resolved)
        if missing:
            return self._result(False, f"command 缺少运行时变量: {missing}", {"missing": missing})
        try:
            proc = subprocess.run(
                resolved,
                shell=True,
                cwd=str(env.workspace),
                capture_output=True,
                text=True,
                timeout=60,
            )
        except subprocess.TimeoutExpired:
            return self._result(False, "command 执行超时", {"command": resolved})
        expect_exit = cfg.get("expect_exit", 0)
        if proc.returncode != expect_exit:
            return self._result(
                False,
                f"退出码 {proc.returncode} != 期望 {expect_exit}",
                {"returncode": proc.returncode, "stdout": proc.stdout, "stderr": proc.stderr},
            )
        if "expect_stdout_contains" in cfg:
            want = cfg["expect_stdout_contains"]
            if want not in proc.stdout:
                return self._result(False, f"stdout 未包含 {want!r}", {"stdout": proc.stdout})
        return self._result(True, "command 通过")
