# Phase 3：Action Semantics Layer 方案草稿（v0，待拍板）

> 状态：**草稿，未改任何代码**。上游：Phase 2 Planning State（已落地）、双维度评测（已端到端验证）。
> 下游：Recovery Controller（`RECOVERY_CONTROLLER_DESIGN.md`）——没有可执行的 action 语义，
> Recovery 只能盲重试（PHASE2_PLAN_REVIEW §9 已确认该排序）。

---

## 0. 一句话结论

**把"动作语义"从三处分散实现收敛为运行时一等状态**：一个 `ActionSemanticsTracker`
随 run 维护「改没改 / 验没验证 / 失败链」三类查询，供 Recovery Controller 的 A1/A2
触发器直接消费；同时消除 Observer 与 activity 的语义表重复。

---

## 1. 问题陈述：语义现在散在三处，互相有缝隙

| 语义 | 现位置 | 性质 | 缺口 |
|---|---|---|---|
| 工具→活动分类（exploring/executing/verifying/…） | `core/events/activity.py::classify_tool` | 运行时、实时 | ✅ 已是唯一表，evals/trace_schema 直接复用 |
| "是否改动了工作区" | `core/events/observer.py::_MUTATING_TOOLS`（只有 `write_file`） | 运行时、被动 | **与 activity 语义表重复且口径不同**（bash 写盘不计 vs `EXECUTING` 含 bash） |
| "失败链"（同工具+同类错误连续失败） | `evals/kama_eval/trace_analyzer.py::_consecutive_failures` | **离线、事后** | 运行时拿不到 → Recovery A1 无法触发 |
| "改了但没验证就收工" | Observer `possible_early_stop`（被动诊断）+ trace_analyzer `verified_after_edit`（离线） | 被动/离线 | Recovery A2 需要**终止分支内实时**判定，现在做不到 |

Recovery 设计 §4 的两个候选触发器都卡在最后一列：A1 要失败链、A2 要
"改动后无验证"，二者目前只有离线版本。**这就是 Phase 3 要补的洞。**

## 2. 目标与非目标

**目标**：
1. 单一语义表：mutating / verifying / reading / planning / communicating 五类，
   `classify_tool` 扩展为唯一权威（Observer、evals 全部改为引用它）。
2. `ActionSemanticsTracker`（可选 loop 协作者，同 `permission_manager`/`compactor` 约定）：
   - 失败链：同工具+同类错误的连续失败计数（按 `tool_use_id` 去重，成功打断即清零）；
   - mutate→verify 状态机：发生过真改动后是否出现过验证动作；
   - 只读查询接口 `is_stuck(n)` / `unverified_at_finish()`，**不做任何干预**（干预是 Recovery 的事）。
3. 关闭时（tracker 为 None）逐字节等价——同一套等价性测试护栏（Recovery §6 的要求前置兑现）。

**非目标**：
- ❌ 不做注入/干预（Recovery §5 的提示注入是下一阶段）
- ❌ 不改 Observer 的检测规则与阈值（刚校准到 precision 1.00，只换它引用的语义表）
- ❌ 不改 evals 评分口径（trace_analyzer 切换到运行时数据后结果必须不变）
- ❌ 不进 bus Event 联合（沿用 activity/observer/plan 的旁路先例）

## 3. 设计

### 3.1 语义表统一（核心争议点，见 Q2）

现状冲突：`_MUTATING_TOOLS = {write_file}`（bash 写盘不计）vs activity 的 `EXECUTING`
（含 bash）。**裁定：保持 Observer 口径**——"改动工作区"以结构化写工具为准，bash 是
黑盒不可信（与 evals HARNESS 口径、Observer 校准结论一致）。为此把 classification
拆成两个正交维度：

- `ActivityKind`（呈现用，现有，不改）：exploring / executing / verifying / …
- `ActionSemantics`（新增，判定用）：`MUTATING` / `VERIFYING` / `READONLY` / `PLANNING` / `COMM`

`classify_action(tool_name, params) -> ActionSemantics` 为唯一入口；
`classify_tool` 内部改为由它派生；`_MUTATING_TOOLS` 删除，Observer 改引用。

### 3.2 ActionSemanticsTracker（`core/actions/tracker.py`，新目录）

```python
class ActionSemanticsTracker:
    """随 run 维护动作语义状态；只记录与查询，不干预。"""
    def on_tool_finished(self, tool_name: str, params: Mapping, ok: bool,
                         error_class: str | None, tool_use_id: str) -> None: ...
    def is_stuck(self, min_chain: int) -> bool: ...          # A1 查询
    def mutated_without_verify(self) -> bool: ...            # A2 查询
    def snapshot(self) -> ActionSemanticsSnapshot: ...       # 落盘/事件用
```

- 失败链键 = `(tool_name, error_class)`；`ok=True` 清零全部链；同键连续计数。
- mutate→verify：`MUTATING` 成功置 `dirty=True`；其后任一 `VERIFYING` 成功置
  `verified_since_edit=True`；再次 MUTATING 重置该标志（验证须在最后一次改动之后）。
- 接线：`loop.py` 工具执行后（与 A1 挂载点相同，Recovery §4）+ 终止分支
  `mark_success()` 前各暴露一个调用点（tracker 为 None 时零开销、零行为差异）。

### 3.3 事件与持久化

- `core/events/semantics.py`：`SemanticsSnapshotEvent`（旁路，照抄 plan 事件写法），
  run 结束时发一条 snapshot（失败链长度、dirty、verified），供 evals 侧交叉验证。
- evals/trace_analyzer 的 `_consecutive_failures` / `verified_after_edit` 增加一条
  "与运行时 snapshot 一致性" 的对账测试（同一 run 两个来源必须相等）。

### 3.4 配置（预留 Recovery 的键位）

```toml
[actions]           # Phase 3 只用于开关与阈值观测，默认关闭采集开销≈0
enabled = true      # tracker 本身默认开（纯记录无副作用）；干预开关留给 [recovery]
stuck_chain = 3     # A1 阈值的观测默认值
```

⚠️ `config.py::_apply_toml` 对未知键硬 SystemExit，须同步登记白名单（Recovery §6 已踩过）。

## 4. 交付物与测试

| 交付物 | 护栏 |
|---|---|
| `core/actions/{__init__,semantics,tracker}.py` | 单元测试含反证（错误类不同不清零、成功打断、verify 后再 mutate 重置） |
| `classify_action` 统一入口 + Observer/evals 改引用 | Observer 全部既有测试不变绿即回滚 |
| loop/runner 接线（可选协作者） | **等价性测试**：tracker=None vs 启用，事件序列 + messages 完全相等 |
| `SemanticsSnapshotEvent` + evals 对账测试 | 离线分析与运行时 snapshot 不一致即红 |

## 5. 开放问题（需要拍板）

| # | 问题 | 建议 |
|---|---|---|
| Q1 | 模块放 `core/actions/` 新目录，还是塞进 `core/events/`？ | 新目录。它不是事件层，是状态层；events 只放 snapshot 定义 |
| Q2 | bash 写盘（`echo > file`）算不算 MUTATING？ | **不算**（Observer/evals 既有口径，校准结论背书）；但语义表里给 bash 单独 `SHELL` 类别留扩展位 |
| Q3 | tracker 默认开还是默认关？ | 默认开（纯记录、无干预、等价性测试兜底）；Recovery 的干预才默认关 |
| Q4 | 本阶段是否顺带把 trace_analyzer 的失败链/验证判定切到运行时 snapshot？ | 切，但保留离线计算作为对账（双源一致才可信）；评分口径不变 |

## 6. 与路线的关系

```
[已完成] Phase 2 Planning State + 双维度评测（三场景族端到端验证通过）
[本草案] Phase 3 Action Semantics Layer      ← 你在这里，待拍板
   ↓ 交付 is_stuck / mutated_without_verify
[下一阶段] Recovery Controller（RECOVERY_CONTROLLER_DESIGN.md §4 二选一 → H0/H1）
```

注意：Recovery 的 13D/13E 前置实验目前被 **DeepSeek 余额（402）阻塞**，与 Phase 3
实现互不阻塞——Phase 3 完成后 Recovery 拿到的就是现成触发器。
