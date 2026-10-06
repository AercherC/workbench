"""
动作语义追踪器（ActionSemanticsTracker，Phase 3）。

职责：随单次 run 增量记录每个工具调用的语义结果，维护三类只读查询状态：
失败链（严格连续 + 同工具峰值 + signature 滑窗历史）、mutate→verify 状态机。

设计边界（Phase 3 方案 §3.4，拍板确认）：
- **只记录与查询，不设阈值、不做任何干预**：查询接口在 Phase 3 运行时没有任何调用方，
  是留给 Recovery Controller（下一阶段）的触发器输入；
- 改动口径：结构化写仍按语义表计数；Bash 只有 ToolResult 携带实际文件状态差异时才计入 dirty，
  不解析任意命令文本推测写盘；
- 按 tool_use_id 幂等：同一次调用的重复 finished 事件只计一次（与 invoke 内部重试
  多次发布 tool.call_failed 的事实对齐，按调用去重）；
- tracker 为 None 时（config 关闭）loop/runner 零开销、零行为差异。
"""

from __future__ import annotations

from collections import Counter, deque
from collections.abc import Mapping
from pathlib import Path

from kama_claude.core.actions.semantics import (
    ActionKind,
    ActionSemantics,
    WorkspaceEffect,
    profile_action,
)
from kama_claude.core.actions.snapshot import FailureSignature, SemanticsSnapshot
from kama_claude.core.tools.errors import is_control_outcome
from kama_claude.core.tools.workspace import resolve_tool_path

# signature 滑窗默认大小：覆盖"最近一段动作"而非全程，防止长 run 无界增长
_DEFAULT_SIGNATURE_WINDOW = 50


class ActionSemanticsTracker:
    """随 run 维护动作语义状态；只记录与查询，不干预（详见模块 docstring）。"""

    def __init__(
        self,
        *,
        signature_window: int = _DEFAULT_SIGNATURE_WINDOW,
        workspace: Path | None = None,
    ) -> None:
        self._window = max(1, signature_window)
        # 工具路径按 session workspace 解析；None 保持 daemon cwd 的既有语义。
        self._workspace = workspace
        # tool_use_id → (tool_name, 画像, 参数)：started 时捕获，finished 时消费
        self._pending: dict[
            str, tuple[str, ActionSemantics, dict[str, object]]
        ] = {}
        self._finished: set[str] = set()
        # --- 失败维度 ---
        self._strict_streak = 0
        self._max_strict = 0
        self._chain_tool: str | None = None   # 同工具连续失败链（与离线分析同口径）
        self._chain_len = 0
        self._max_same_tool = 0
        self._signatures: deque[tuple[str, str]] = deque(maxlen=self._window)
        self._total_failures = 0
        self._control_denials = 0
        # --- mutate→verify 状态机（结构化写与已观测工作区差异均算实际改动） ---
        self._dirty = False
        self._verified_since_mutation = False
        self._structured_mutations = 0
        self._observed_workspace_mutations = 0
        self._structured_attempts = 0
        self._verified_after_structured: bool | None = None
        # 成功结构化写入后必须逐文件 read-back；强验证（如 pytest）可整体清空。
        self._pending_verification_paths: set[Path] = set()
        # --- 其他 ---
        self._verification_events = 0
        self._finish_notified = False

    # --- 生命周期调用点（loop/runner 接线） -------------------------------------

    # 工具执行前调用：捕获语义画像；结构化写尝试驱动"结构化口径"状态机
    def on_tool_started(
        self, tool_name: str, params: Mapping[str, object], tool_use_id: str
    ) -> None:
        sem = profile_action(tool_name, params)
        self._pending[tool_use_id] = (tool_name, sem, dict(params))
        if sem.kind is ActionKind.WRITE:
            # 与离线 verified_after_edit 对齐：验证必须发生在最后一次结构化写尝试之后
            self._structured_attempts += 1
            self._verified_after_structured = False

    # 工具调用收尾调用（成功或最终失败各一次；按 tool_use_id 幂等）
    def on_tool_finished(
        self,
        tool_use_id: str,
        *,
        ok: bool,
        error_class: str | None,
        workspace_changes: list[str] | None = None,
    ) -> None:
        if tool_use_id in self._finished:
            return  # 同一次调用的重复收尾（内部重试等）只计一次
        record = self._pending.pop(tool_use_id, None)
        if record is None:
            return  # 未知调用（如 tracker 中途挂载）：防御性忽略
        tool_name, sem, params = record
        self._finished.add(tool_use_id)
        changed_paths = [
            canonical
            for raw in (workspace_changes or [])
            if (canonical := self._canonical_path(raw)) is not None
        ]
        observed_change = bool(workspace_changes)
        if observed_change:
            self._dirty = True
            self._verified_since_mutation = False
            self._observed_workspace_mutations += 1
            self._pending_verification_paths.update(changed_paths)
            if self._structured_attempts > 0:
                self._verified_after_structured = False
        if ok:
            # 任何成功打断严格链与同工具链
            self._strict_streak = 0
            self._chain_tool, self._chain_len = None, 0
            if sem.is_verification and not observed_change:
                self._verification_events += 1
                self._verified_since_mutation = True
                if self._structured_attempts > 0:
                    self._verified_after_structured = True
                # 既有 bash/test 等强验证覆盖当前所有结构化改动，保持原有语义。
                self._pending_verification_paths.clear()
            elif tool_name == "read_file":
                # read_file 静态上仍是 READ；只有成功读回此前修改的同一路径才算验证。
                read_path = self._canonical_path(params.get("path"))
                if read_path is not None and read_path in self._pending_verification_paths:
                    self._pending_verification_paths.remove(read_path)
                    self._verification_events += 1
                    if not self._pending_verification_paths:
                        self._verified_since_mutation = True
                        if self._structured_attempts > 0:
                            self._verified_after_structured = True
            if sem.workspace_effect is WorkspaceEffect.DEFINITE:
                self._dirty = True
                self._verified_since_mutation = False
                if sem.kind is ActionKind.WRITE:
                    self._structured_mutations += 1
                    mutation_path = self._canonical_path(params.get("path"))
                    if mutation_path is not None:
                        self._pending_verification_paths.add(mutation_path)
            return

        # 权限/策略拒绝是控制面成功，单独计数但不污染执行失败链和恢复指标。
        if is_control_outcome(error_class):
            self._control_denials += 1
            return

        # --- 失败：严格链（任何工具）+ 同工具链 + signature 滑窗 ---
        error = error_class or "unknown"
        self._strict_streak += 1
        self._max_strict = max(self._max_strict, self._strict_streak)
        if self._chain_tool == tool_name:
            self._chain_len += 1
        else:
            self._chain_tool, self._chain_len = tool_name, 1
        self._max_same_tool = max(self._max_same_tool, self._chain_len)
        self._signatures.append((tool_name, error))
        self._total_failures += 1

    # 终止分支调用点（mark_success 前）：Phase 3 仅记录触达事实；
    # Recovery 阶段将在此处消费 mutated_without_verify()（A2 实时判定）
    def note_run_finishing(self) -> None:
        self._finish_notified = True

    # --- 只读查询（Phase 3 运行时无调用方；Recovery 阶段的 A1/A2 触发器输入） ------

    # 严格连续失败次数：任何成功清零，失败（按调用去重）累加
    def strict_failure_streak(self) -> int:
        return self._strict_streak

    # 返回本 run 内控制面拒绝次数，供快照和评估区分安全拦截与执行失败
    def control_denials(self) -> int:
        return self._control_denials

    # 最近一段动作中的 failure signature 历史：键 (tool_name, error_class)，不要求连续
    def signature_history(self) -> Mapping[tuple[str, str], int]:
        return Counter(self._signatures)

    # 将工具路径交给现有 workspace resolver，再统一解析为可比较的绝对路径。
    # 不在 Tracker 中复制 Windows 大小写、盘符或路径穿越规则。
    def _canonical_path(self, raw: object) -> Path | None:
        if not isinstance(raw, str) or not raw:
            return None
        try:
            return resolve_tool_path(raw, self._workspace).resolve(strict=False)
        except (OSError, RuntimeError, ValueError):
            return None

    # A2 查询：出现过结构化写或已观测文件变更、且其后没有验证成功
    def mutated_without_verify(self) -> bool:
        return self._dirty and not self._verified_since_mutation

    # 查询是否发生过成功的结构化写入，供只针对该类写入的调用方使用。
    def has_structured_mutations(self) -> bool:
        return self._structured_mutations > 0

    # 会话收尾查询：出现过结构化写或 Bash 文件状态快照确认的工作区变更
    def has_workspace_mutations(self) -> bool:
        return self._dirty

    # 固化为可序列化快照（供 semantics.snapshot 事件与对账使用）
    def snapshot(self) -> SemanticsSnapshot:
        counts = Counter(self._signatures)
        ranked = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0][0], kv[0][1]))
        return SemanticsSnapshot(
            strict_failure_streak=self._strict_streak,
            max_strict_failure_streak=self._max_strict,
            max_same_tool_failure_streak=self._max_same_tool,
            total_failures=self._total_failures,
            control_denials=self._control_denials,
            signatures=[
                FailureSignature(tool=t, error_class=e, count=c) for (t, e), c in ranked
            ],
            signature_window=self._window,
            dirty=self._dirty,
            verified_since_mutation=self._verified_since_mutation,
            structured_mutations=self._structured_mutations,
            observed_workspace_mutations=self._observed_workspace_mutations,
            structured_mutation_attempts=self._structured_attempts,
            verified_after_structured_mutation=self._verified_after_structured,
            verification_events=self._verification_events,
            finish_notified=self._finish_notified,
        )


__all__ = ["ActionSemanticsTracker"]
