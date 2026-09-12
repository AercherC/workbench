"""
通用重复调用守卫（RepetitionGuard，doom-loop L1）。

职责：检测"同一工具以完全相同参数被严格连续调用"的 doom-loop 形态，越阈产出一次性提醒。
架构位置：Core 核心运行层的可选协作者（同 tracker/registry 模式），由 runner 按开关装配进
AgentLoop；guard 为 None 时零开销、零行为差异。

设计口径（docs/next_phase_gap_analysis.md 第五节，2026-09-12 拍板）：
- 键 = (tool_name, 规范化参数摘要)：bash 取 command.strip()，其余工具 sort_keys JSON；
  tool_use_id 不参与（同一次调用的重试场景由 id 去重逻辑另行处理，这里看的是模型意图）；
- **严格连续** ≥ 3 次触发：任何异键调用打断重置；成功与失败都计数——反复成功读同一
  文件也是 doom，失败连击另有 tracker 失败链，两者正交（guard 不写 tracker 状态）；
- 同一键每次 run 最多提醒一次（节流）：提醒本身不能变成新的循环；模型无视提醒继续
  重复正是 L2/L3 的升级信号，由跑批触发率数据判定；
- 纯 L1 提醒：不动 tracker 状态与 evals 口径、不发新总线事件、不进权限层
  （OpenCode 形态的 ASK 升级留待数据支持）；
- 观察点在调用提交时（执行前按提交次序 observe），与完成次序无关——并行段安全；
- 阈值为模块常量，不进 config（延续"无阈值键"拍板）。
"""

from __future__ import annotations

import json
import logging
from collections.abc import Mapping

log = logging.getLogger(__name__)

# doom-loop 触发阈值：严格连续同键次数（对照 OpenCode 权限键 doom_loop 的 ×3 口径）
REPEAT_THRESHOLD = 3

# doom-loop L1 提醒文本：经 append_step_note 与写后提醒同路径注入（tool_result 消息尾部）
DOOM_LOOP_REMINDER = (
    "<system-reminder>"
    "The same tool call (same tool and identical arguments) has been made 3 times "
    "in a row; the result will very likely be identical again. Do not simply repeat "
    "it: change the arguments, use a different tool, or re-evaluate the approach first."
    "</system-reminder>"
)

# 规范化参数摘要：bash 只取命令文本（strip 后），其余工具用 sort_keys JSON（default=str 兜底）
def _param_summary(tool_name: str, params: Mapping[str, object]) -> str:
    if tool_name == "bash":
        command = params.get("command")
        return command.strip() if isinstance(command, str) else ""
    return json.dumps(params, sort_keys=True, ensure_ascii=False, default=str)


class RepetitionGuard:
    """doom-loop L1 检测器：严格连续同键计数，越阈且未节流时返回一次性提醒文本。"""

    def __init__(self, *, threshold: int = REPEAT_THRESHOLD) -> None:
        self._threshold = threshold
        # 严格连续状态：最近一键 + 连续次数（异键即重置）
        self._last_key: tuple[str, str] | None = None
        self._streak = 0
        # 已提醒过的键：每键每次 run 最多提醒一次
        self._reminded: set[tuple[str, str]] = set()

    # 提交时观察一次工具调用；同键连续达到阈值且该键未提醒过时返回提醒文本，否则 None
    def observe(self, tool_name: str, params: Mapping[str, object]) -> str | None:
        key = (tool_name, _param_summary(tool_name, params))
        if key == self._last_key:
            self._streak += 1
        else:
            self._last_key = key
            self._streak = 1
        if self._streak < self._threshold or key in self._reminded:
            return None
        self._reminded.add(key)
        log.info(
            "doom-loop reminder: tool=%s repeated %d times consecutively, key=%s",
            tool_name,
            self._streak,
            key[1][:120],
        )
        return DOOM_LOOP_REMINDER


__all__ = ["DOOM_LOOP_REMINDER", "REPEAT_THRESHOLD", "RepetitionGuard"]
