"""
本地子进程 Agent 适配层。

职责：以独立 Python 子进程运行真实 AgentRunner，避免在主 EvalRunner 中切换 cwd。
架构位置：位于 Eval 执行支撑层，连接 TrialRunner 与 worker 子进程。
主要流程：写 request.json → 拉起 worker 子进程(cwd=workspace) → 读 result.json → AgentRunArtifact。
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path

from evals.kama_eval.agent.base import AgentAdapter
from evals.kama_eval.environment.base import TrialEnvironment
from evals.kama_eval.schema import AgentRunArtifact, EvalCase

# evals/kama_eval/agent/direct_subprocess.py → parents[3] = 项目根（含 evals/ 与 src/）
_PROJECT_ROOT = Path(__file__).resolve().parents[3]

# v0 默认放行的核心工具；不含子 Agent，保证用例可复现、不扩散
DEFAULT_TOOL_WHITELIST = [
    "read_file",
    "write_file",
    "list_dir",
    "bash",
    "note_save",
    "task_plan",
    "task_update",
    "task_list",
    "task_get",
]


class DirectSubprocessAgentAdapter(AgentAdapter):
    """在隔离 workspace 内以子进程运行 Agent；主进程不切换 cwd，整体受 timeout 约束。"""

    # payload_trace（T3 评测基建）：True 时 worker 开启 LLM 载荷 trace（含 system-reminder
    # 注入证据）；默认关闭以控制产物体积——消息载荷随步数二次增长，全量批测不宜常开。
    # extra_tools（T3.3 对照组）：追加到默认白名单之后的工具（如 edit,glob,grep），
    # 供扩展白名单对照组与默认组做同口径对比
    def __init__(
        self,
        tool_whitelist: list[str] | None = None,
        *,
        payload_trace: bool = False,
        extra_tools: list[str] | None = None,
    ) -> None:
        self._tool_whitelist = (tool_whitelist or DEFAULT_TOOL_WHITELIST) + list(extra_tools or [])
        self._payload_trace = payload_trace

    async def run(self, case: EvalCase, env: TrialEnvironment) -> AgentRunArtifact:
        workspace = env.workspace
        request = {
            "turns": [t.input for t in case.turns],
            "workspace": str(workspace),
            "limits": {
                "max_steps": case.limits.max_steps,
                "timeout_seconds": case.limits.timeout_seconds,
            },
            "tool_whitelist": self._tool_whitelist,
            # case 标识透传 worker，随 manifest.json 落盘（保证复现可溯源）
            "case_id": case.id,
            "case_version": case.version,
            # C2 Permission：有档案才挂 PermissionManager；无则 worker 保持 permission_manager=None
            "permission_profile": (
                case.permission_profile.model_dump() if case.permission_profile is not None else None
            ),
            # per-trial payload trace 开关：默认 False，CLI --payload-trace 打开
            "payload_trace": self._payload_trace,
        }
        req_path = workspace / ".eval_request.json"
        res_path = workspace / ".eval_result.json"
        req_path.write_text(json.dumps(request, ensure_ascii=False), encoding="utf-8")

        env_vars = dict(os.environ)
        extra = str(_PROJECT_ROOT) + os.pathsep + str(_PROJECT_ROOT / "src")
        env_vars["PYTHONPATH"] = (extra + os.pathsep + env_vars["PYTHONPATH"]) if env_vars.get("PYTHONPATH") else extra
        # 子进程内关闭 trace，避免污染用户 trace 文件
        env_vars["KAMA_TRACE_ENABLED"] = "0"
        # 把当前解释器所在目录（venv Scripts）放入 PATH，让 coding agent 能跑
        # `python -m pytest` 自验证（bash 工具子进程继承该 env）
        scripts_dir = os.path.dirname(sys.executable)
        if scripts_dir and scripts_dir not in env_vars.get("PATH", ""):
            env_vars["PATH"] = scripts_dir + os.pathsep + env_vars.get("PATH", "")
        # 合并 Trial 注入的 per-trial 环境变量（如 KAMA_EVAL_TOKEN nonce）；
        # trial.env 覆盖主进程继承值，保证 per-trial 隔离生效
        env_vars.update(env.env)

        proc = await asyncio.create_subprocess_exec(
            sys.executable,
            "-m",
            "evals.kama_eval.worker",
            str(req_path),
            str(res_path),
            cwd=str(workspace),
            env=env_vars,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            stdout, stderr = await asyncio.wait_for(
                proc.communicate(), timeout=case.limits.timeout_seconds
            )
        except TimeoutError:
            proc.kill()
            await proc.communicate()
            raise RuntimeError(
                f"eval worker timeout after {case.limits.timeout_seconds}s case={case.id}"
            ) from None

        if proc.returncode != 0:
            raise RuntimeError(
                f"eval worker failed rc={proc.returncode} case={case.id}\n"
                f"stdout:\n{stdout.decode(errors='replace')}\n"
                f"stderr:\n{stderr.decode(errors='replace')}"
            )

        artifact = AgentRunArtifact.model_validate_json(res_path.read_text(encoding="utf-8"))
        artifact.stdout = stdout.decode(errors="replace")
        artifact.stderr = stderr.decode(errors="replace")
        return artifact
