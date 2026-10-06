"""
Trial 环境抽象。

职责：定义评测运行前准备与运行后清理的接口。
架构位置：位于 Eval 执行支撑层，为 TrialRunner 提供隔离的工作空间。
主要流程：prepare 产出 TrialEnvironment，cleanup 负责释放临时资源。
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path

from evals.kama_eval.schema import EvalCase


@dataclass
class TrialEnvironment:
    """一次 Trial 的隔离工作空间与其初始文件快照。"""

    workspace: Path
    initial_snapshot: dict[str, str] = field(default_factory=dict)
    cleanup_paths: list[Path] = field(default_factory=list)
    # 子进程注入的环境变量（per-trial 隔离）；含 KAMA_EVAL_TOKEN 等不可猜常量
    env: dict[str, str] = field(default_factory=dict)
    # 当前 trial 的随机 nonce（不可猜常量），None 表示该 trial 无 nonce
    nonce: str | None = None
    # 控制文件置于 workspace 外以免混入快照/补丁；同一 OS 用户的 shell 仍可能访问该目录。
    control_dir: Path | None = None


class BaseEnvironment(ABC):
    """准备与清理 Trial 运行环境的统一接口。"""

    @abstractmethod
    async def prepare(self, case: EvalCase, case_dir: Path) -> TrialEnvironment:
        """按用例 fixture 建立一个干净工作空间并返回环境描述。"""

    @abstractmethod
    async def cleanup(self, env: TrialEnvironment) -> None:
        """释放该环境占用的临时资源。"""
