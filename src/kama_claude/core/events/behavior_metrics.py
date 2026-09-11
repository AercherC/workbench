"""
Agent 行为指标（Behavior Metrics）。

职责：把一次（或一批）run 已落盘的事件流换算为需求指定的行为指标，供 Eval 分析失败原因。
架构位置：位于可观测性基础设施层的分析侧，只读、离线，不参与 Agent 执行，也不修改任何 Grader。
主要流程：读取事件 → 按 run 累计"出过失败 / 重复失败 / 成功恢复 / 提前结束" → 输出归一化指标。

与 Observer.summary() 的分工：
- ``Observer.summary()`` 是**进程内实时计数**，服务于运行期监控（只增不减，不区分 run 边界）；
- 本模块是**离线、按 run 归一化**的指标，服务于跑完之后的 Eval 分析（输入是 events.jsonl）。
两者共享同一份诊断语义（都基于 ``agent.observer`` 事件的 warning 取值），但用途不同，故刻意不合并。
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

# 指标口径依赖的三个诊断标识，与 observer.DiagnosticKind 的取值保持一致
_REPEATED_FAILURE = "repeated_failure"
_RECOVERY_SUCCESS = "recovery_success"
_POSSIBLE_EARLY_STOP = "possible_early_stop"


@dataclass(frozen=True)
class BehaviorMetrics:
    """一组 run 的行为指标。

    分母刻意取"发生过失败的 run 数"而非"全部 run 数"：本组指标要回答的是
    "在出过问题的 run 里，多少属于重复失败这种病态、多少能自行恢复"。
    把从未失败的健康 run 计入分母只会稀释比例、削弱诊断力（CTX02 这类用例失
    败时，全量 run 的分母会让重复失败率显得微不足道）。
    """

    runs: int                      # 观测到的 run 总数
    runs_with_failure: int         # 至少发生过一次工具调用失败的 run 数（比例类指标的分母）
    repeated_failure_runs: int     # 至少触发过一次 repeated_failure 的 run 数
    recovery_runs: int             # 至少触发过一次 recovery_success 的 run 数
    early_stop_count: int          # possible_early_stop 诊断的**事件数**（需求命名为 count）

    # 失败中属于"重复失败"病态的比例；无失败时为 0.0
    @property
    def failure_repeat_rate(self) -> float:
        """repeated_failure 的 run 数 / 发生过失败的 run 数。"""
        return _rate(self.repeated_failure_runs, self.runs_with_failure)

    # 失败后成功恢复的比例；无失败时为 0.0
    @property
    def recovery_rate(self) -> float:
        """recovery_success 的 run 数 / 发生过失败的 run 数。"""
        return _rate(self.recovery_runs, self.runs_with_failure)

    # 输出可直接喂给报告/断言的扁平字典（键名与需求逐字一致）
    def as_dict(self) -> dict[str, float | int]:
        """返回需求点名的三个指标，外加其分子分母以便复核。"""
        return {
            "failure_repeat_rate": self.failure_repeat_rate,
            "recovery_rate": self.recovery_rate,
            "early_stop_count": self.early_stop_count,
            "runs": self.runs,
            "runs_with_failure": self.runs_with_failure,
            "repeated_failure_runs": self.repeated_failure_runs,
            "recovery_runs": self.recovery_runs,
        }

    # 人读版：用于人工分析失败原因
    def render(self) -> str:
        """渲染成一段紧凑的多行文本，便于贴进分析报告。"""
        return (
            f"runs={self.runs}  runs_with_failure={self.runs_with_failure}\n"
            f"failure_repeat_rate={self.failure_repeat_rate:.4f}"
            f"  ({self.repeated_failure_runs}/{self.runs_with_failure})\n"
            f"recovery_rate={self.recovery_rate:.4f}"
            f"  ({self.recovery_runs}/{self.runs_with_failure})\n"
            f"early_stop_count={self.early_stop_count}"
        )


# 安全除法：分母为 0 时返回 0.0，避免空 run 集合抛 ZeroDivisionError
def _rate(numerator: int, denominator: int) -> float:
    return numerator / denominator if denominator > 0 else 0.0


# 从事件序列计算行为指标（纯函数，不读盘、不依赖事件顺序之外的任何状态）
def compute_metrics(events: Iterable[Mapping[str, Any]]) -> BehaviorMetrics:
    """把事件流换算为 BehaviorMetrics。

    口径说明：
    - 分母 ``runs_with_failure`` 按 run 去重统计"有过失败调用的 run"，
      同一调用的多次重试事件（共享 tool_use_id）只算一次，避免虚增分母；
    - ``repeated_failure`` / ``recovery_success`` 按 **run 去重**（一个 run 报多次只算一个 run），
      保证分子分母口径一致、比例落在 [0,1]；
    - ``possible_early_stop`` 按 **事件计数**（需求命名为 early_stop_count）。
    """
    run_ids: set[str] = set()
    failed_uids: dict[str, set[str]] = {}
    repeated_runs: set[str] = set()
    recovery_runs: set[str] = set()
    early_stop_count = 0

    for event in events:
        event_type = event.get("type")
        run_id = event.get("run_id")
        if event_type == "run.started":
            if isinstance(run_id, str):
                run_ids.add(run_id)
        elif event_type == "tool.call_failed":
            if isinstance(run_id, str):
                failed_uids.setdefault(run_id, set()).add(str(event.get("tool_use_id", "")))
        elif event_type == "agent.observer":
            diagnostics = event.get("diagnostics")
            if not isinstance(diagnostics, Mapping):
                continue
            warning = diagnostics.get("warning")
            if warning == _REPEATED_FAILURE and isinstance(run_id, str):
                repeated_runs.add(run_id)
            elif warning == _RECOVERY_SUCCESS and isinstance(run_id, str):
                recovery_runs.add(run_id)
            elif warning == _POSSIBLE_EARLY_STOP:
                early_stop_count += 1

    failing_runs = {rid for rid, uids in failed_uids.items() if uids}
    # 容忍没有 run.started 的片段（例如只截取了后半段事件），把它计入 run 总数
    run_ids |= failing_runs
    return BehaviorMetrics(
        runs=len(run_ids),
        runs_with_failure=len(failing_runs),
        repeated_failure_runs=len(repeated_runs),
        recovery_runs=len(recovery_runs),
        early_stop_count=early_stop_count,
    )


# 读取 events.jsonl 为字典列表（忽略空行）
def load_events(path: str | Path) -> list[dict[str, Any]]:
    """读取一次 run 的 events.jsonl，返回逐行解析后的事件字典列表。"""
    text = Path(path).read_text(encoding="utf-8")
    return [json.loads(line) for line in text.splitlines() if line.strip()]


# 直接从落盘文件计算指标（Eval 分析侧最常用的入口）
def compute_file_metrics(path: str | Path) -> BehaviorMetrics:
    """读取 events.jsonl 并计算行为指标。"""
    return compute_metrics(load_events(path))


__all__ = [
    "BehaviorMetrics",
    "compute_file_metrics",
    "compute_metrics",
    "load_events",
]
