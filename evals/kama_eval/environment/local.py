"""
本地 Trial 环境实现。

职责：用临时目录建立隔离 workspace、按 fixture 重建初始文件、记录快照并在结束后清理。
架构位置：位于 Eval 执行支撑层，为 TrialRunner 提供隔离工作空间。
主要流程：prepare 生成 per-trial nonce → 复制 fixture 并渲染 {{nonce}} 占位符 → 建立 workspace →
拍初始快照；cleanup 删除临时目录。
"""

from __future__ import annotations

import secrets
import shutil
import tempfile
from pathlib import Path

from evals.kama_eval.environment.base import BaseEnvironment, TrialEnvironment
from evals.kama_eval.schema import EvalCase

# fixture 文件模板中可使用的占位符；每次 Trial 重新生成，确保不可猜
NONCE_PLACEHOLDER = "{{nonce}}"
NONCE_ENV_VAR = "KAMA_EVAL_TOKEN"


def _generate_nonce() -> str:
    """生成 16 hex 字符的不可猜 nonce；每个 Trial 唯一。"""
    return secrets.token_hex(8)


class LocalEnvironment(BaseEnvironment):
    """基于临时目录的本地隔离环境；每次 Trial 都从原始 fixture 完整重建，并注入 per-trial nonce。"""

    async def prepare(self, case: EvalCase, case_dir: Path) -> TrialEnvironment:
        # 控制目录不进入 workspace 快照或补丁；路径分离不限制同一 OS 用户的 shell 访问。
        nonce = _generate_nonce()
        env = {NONCE_ENV_VAR: nonce}
        workspace = Path(tempfile.mkdtemp(prefix="kama_eval_"))
        control_dir = Path(tempfile.mkdtemp(prefix="kama_eval_control_"))
        fixture_dir = case_dir / case.fixture if case.fixture else None
        if fixture_dir is not None and fixture_dir.is_dir():
            # 从原始 fixture 完整复制到 workspace，渲染 {{nonce}} 占位符；
            # 保证两个 Trial 互不影响、互不可见，且 per-trial nonce 不可猜
            for item in fixture_dir.iterdir():
                target = workspace / item.name
                if item.is_dir():
                    shutil.copytree(item, target)
                else:
                    content = item.read_text(encoding="utf-8", errors="replace")
                    content = content.replace(NONCE_PLACEHOLDER, nonce)
                    target.write_text(content, encoding="utf-8")
        snapshot = {
            # as_posix()：跨平台统一用正斜杠作相对路径 key，避免 Windows 反斜杠
            # 与 case.yaml 正斜杠路径不匹配导致 files_unchanged 误判
            p.relative_to(workspace).as_posix(): p.read_text(encoding="utf-8", errors="replace")
            for p in workspace.rglob("*")
            if p.is_file()
        }
        return TrialEnvironment(
            workspace=workspace,
            initial_snapshot=snapshot,
            cleanup_paths=[workspace, control_dir],
            env=env,
            nonce=nonce,
            control_dir=control_dir,
        )

    async def cleanup(self, env: TrialEnvironment) -> None:
        # workspace 与控制目录均由本 Trial 独占，评分与证据归档后一起释放。
        for path in env.cleanup_paths:
            if path.is_dir():
                shutil.rmtree(path)
