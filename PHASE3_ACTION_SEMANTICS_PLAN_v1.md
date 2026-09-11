# Phase 3：Action Semantics Layer 方案（v1，按评审意见修订，未改任何代码）

> 状态：**方案修订版，未改任何代码**。上游：Phase 2 Planning State（已落地）、双维度评测（已端到端验证）。
> 下游：Recovery Controller（`RECOVERY_CONTROLLER_DESIGN.md`）——没有可执行的 action 语义，
> Recovery 只能盲重试（PHASE2_PLAN_REVIEW §9 已确认该排序）。
>
> **v0 → v1 修订摘要**（对应评审意见 1–8）：
> 1. `ActionSemantics` 从单一互斥枚举改为**正交属性模型**（ActionKind × WorkspaceEffect × is_verification × RetrySafety）；
> 2. bash 不再"一刀切非 MUTATING"：未知命令默认 `WorkspaceEffect.POSSIBLE`，高置信写盘命令判 `DEFINITE`；
> 3. 唯一入口收敛为 `profile_action(tool_name, params) -> ActionSemantics`，ActivityKind / Observer / Tracker / Eval 全部从语义结果**派生**，不再各自维护分类表；
> 4. Tracker 同时维护**严格连续失败计数**与**failure signature 历史**两个维度；Phase 3 只记录，不设 Recovery 阈值；
> 5. Tracker 默认开启，等价性测试口径明确为：messages 等价 + 既有行为事件等价 + 允许并排除新增 `semantics.snapshot` 事件；
> 6. Eval 评分**只信离线 trace analyzer**，runtime snapshot 降级为第二数据源做一致性对账；无 snapshot 的 run 仍可完整离线评测；
> 7. `SemanticsSnapshotEvent` 只服务观测与 Eval，不参与任何运行时决策；
> 8. 语义模块整体放 `core/actions/`，不进 `core/events/`（含 snapshot 事件定义）。

---

## 0. 一句话结论

**用一张正交的"动作语义画像"取代三处分散且口径不一的分类表**：`profile_action(tool_name, params)`
对每次工具调用产出四个正交属性（做什么 / 动没动工作区 / 是不是验证 / 重试危不危险），
ActivityKind、Observer、Tracker、Eval 全部从这份画像派生；`ActionSemanticsTracker`
随 run 只记录（严格失败链 + signature 历史 + mutate→verify），供 Recovery Controller 的
A1/A2 触发器直接消费——Phase 3 全程零干预、零行为变化。

---

## 1. 问题陈述：语义现在散在三处，互相有缝隙

（与 v0 相同，现状未变）

| 语义 | 现位置 | 性质 | 缺口 |
|---|---|---|---|
| 工具→活动分类（exploring/executing/verifying/…） | `core/events/activity.py::classify_tool` | 运行时、实时 | ✅ 已是唯一表，evals/trace_schema 直接复用 |
| "是否改动了工作区" | `core/events/observer.py::_MUTATING_TOOLS`（只有 `write_file`） | 运行时、被动 | **与 activity 语义表重复且口径不同**（bash 写盘不计 vs `EXECUTING` 含 bash） |
| "失败链"（同工具+同类错误连续失败） | `evals/kama_eval/trace_analyzer.py::_consecutive_failures` | **离线、事后** | 运行时拿不到 → Recovery A1 无法触发 |
| "改了但没验证就收工" | Observer `possible_early_stop`（被动诊断）+ trace_analyzer `verified_after_edit`（离线） | 被动/离线 | Recovery A2 需要**终止分支内实时**判定，现在做不到 |

v0 的修复方向（单一互斥枚举 + bash 一律非 MUTATING）有三处结构性缺陷，v1 针对性重做：

| # | v0 缺陷 | v1 修正 |
|---|---|---|
| 1 | 单一枚举把"阶段呈现 / 工作区副作用 / 验证语义 / 重试安全性"四个正交概念压进一维，bash 写盘问题无解（判 MUTATING 会破坏 Observer 口径，不判又丢失信息） | 拆成四个正交属性，各概念各归其位 |
| 2 | bash 非 MUTATING = 把"未知命令可能有副作用"这个真实风险抹成零，Recovery 将来无法区分 `pwd` 和 `rm -rf` | bash 默认 `POSSIBLE`，仅高置信写盘命令升 `DEFINITE`；Observer 的既有判定**不消费** bash 副作用（见 §3.3），行为不受影响 |
| 3 | 语义表（classify_action）与 ActivityKind 派生关系模糊，且把 `SemanticsSnapshotEvent` 放进 `core/events/` 混淆了"状态层"与"事件层" | 统一入口 `profile_action`，所有消费方派生；模块整体落 `core/actions/` |

---

## 2. 目标与非目标

**目标**：
1. **正交语义模型**（§3.1）：`ActionKind` / `WorkspaceEffect` / `is_verification` / `RetrySafety`
   四个独立属性组成 `ActionSemantics`，`profile_action(tool_name, params)` 为唯一权威入口。
2. **全量派生、零重复表**（§3.3）：`classify_tool` 改为从 `profile_action` 派生（输出逐字节不变）；
   Observer 的改动判定与验证判定改为引用派生谓词（判定结果与现行为完全一致，`_MUTATING_TOOLS` 删除）；
   Tracker 与 evals 的判定同样从语义画像取数。
3. **`ActionSemanticsTracker`（默认开启，纯记录）**（§3.4）：
   - 严格连续失败次数（任何成功即清零）；
   - 最近一段动作中的 `(tool_name, error_class)` failure signature 历史（不要求连续）；
   - mutate→verify 状态机；
   - **只读查询接口，Phase 3 不设置任何 Recovery 阈值、不做任何干预**。
4. **Agent 行为不变**（§4 测试护栏）：tracker 启用与否，messages 等价、既有行为事件等价，
   仅允许额外出现 `semantics.snapshot` 事件（比较时排除）。

**非目标**：
- ❌ 不做注入/干预（Recovery §5 的提示注入是下一阶段）；**Phase 3 不设 Recovery 阈值**
- ❌ 不改 Observer 的检测规则与阈值（刚校准到 precision 1.00；只把它引用的表换成派生谓词，判定结果不变）
- ❌ 不改 evals 评分口径（离线 trace analyzer 仍是唯一评分依据；snapshot 只做对账，见 §3.6）
- ❌ 不进 bus Event 联合（沿用 activity/observer/plan 的旁路先例）
- ❌ 语义模块不进 `core/events/`（它是状态层 + 画像层，不是事件层；snapshot 事件定义也放 `core/actions/`，见 §3.5）

---

## 3. 设计

### 3.1 正交语义模型（核心，取代 v0 的单一枚举）

位置：`core/actions/semantics.py`。

```python
class ActionKind(StrEnum):
    """这个动作"是什么类型的事"。与呈现无关，纯语义。"""
    READ = "read"        # 读工作区：read_file / list_dir / glob / grep
    WRITE = "write"      # 结构化写工具：write_file（只认结构化写，bash 永远不是 WRITE）
    SHELL = "shell"      # bash / 任意 shell 命令（副作用交给 WorkspaceEffect 表达）
    PLAN = "plan"        # 规划与编排：task_plan / task_update / task_list / task_get / spawn_agent
    COMM = "comm"        # 预留：对外通信类工具（当前无实例）
    OTHER = "other"      # 未登记工具（保守兜底）


class WorkspaceEffect(StrEnum):
    """这个动作"会不会改动工作区"。与 ActionKind 正交：SHELL 也可以 DEFINITE，WRITE 也可以 NONE。"""
    NONE = "none"          # 确定无副作用（纯读）
    POSSIBLE = "possible"  # 可能有副作用且无法排除（默认给一切未知 shell 命令）
    DEFINITE = "definite"  # 确定有副作用（结构化写工具成功执行；高置信写盘 shell 命令）


class RetrySafety(StrEnum):
    """失败后原样重试是否安全。**Phase 3 只存储、不消费**（见下方"RetrySafety 边界"）。"""
    SAFE = "safe"        # 幂等/纯读，重试无累积风险
    UNKNOWN = "unknown"  # 无法判断（默认值，含任意未知命令）
    UNSAFE = "unsafe"    # 已知非幂等，重放有累积副作用风险


@dataclass(frozen=True)
class ActionSemantics:
    """一次工具调用的语义画像：四个正交属性，缺一不可。"""
    kind: ActionKind
    workspace_effect: WorkspaceEffect
    is_verification: bool
    retry_safety: RetrySafety
```

**为什么是正交属性而不是枚举**（对应评审意见 1）：
- `bash "pytest"` 需要同时表达 `SHELL + is_verification=True`；
- `bash "rm -rf build"` 需要同时表达 `SHELL + DEFINITE + UNSAFE`；
- `write_file` 需要表达 `WRITE + DEFINITE`，而 `bash "echo hi > f.txt"` 是 `SHELL + DEFINITE`——
  二者对 Tracker 的"工作区被改过"同样成立，但 Observer 只认前者（既有校准口径，见 §3.3）；
- 单一互斥枚举无法同时携带这四件事，必然逼出第二张表——正是 v0 想消灭的东西。

**RetrySafety 边界（拍板补充，编码前最后一条修正）**：
`RetrySafety` 在 Phase 3 **只存储、不消费**——它只出现在 `ActionSemantics` 画像与
`SemanticsSnapshot` 快照字段里，**运行时没有任何代码路径读取它做决策**（不拦截重试、
不改变 invoke 内部重试次数、不进 permission/loop/runner 判断）。引入它只为把语义信息
随快照记录下来，供 Recovery 阶段（Phase 4+）作为决策输入。护栏：等价性测试覆盖
"RetrySafety 值被人为改错也不影响 Agent 行为"；快照对账不校验 retry_safety 与行为的因果。

**默认映射表**（结构化工具；bash 单独见 §3.2）：

| 工具 | kind | workspace_effect | is_verification | retry_safety |
|---|---|---|---|---|
| `read_file` / `list_dir` / `glob` / `grep` | READ | NONE | False | SAFE |
| `write_file` | WRITE | DEFINITE | False | UNKNOWN* |
| `task_plan` / `task_update` / `task_list` / `task_get` / `spawn_agent` | PLAN | NONE | False | SAFE |
| 未登记工具 | OTHER | POSSIBLE | False | UNKNOWN |

\* `write_file` 失败可能部分生效（截断后未写完），重试方向安全但结果不确定，保守记 UNKNOWN，
留给 Recovery 阶段按工具细化；Phase 3 只记录不消费。

### 3.2 bash 剖析规则（修正 v0 的"一刀切非 MUTATING"）

位置：`core/actions/shell.py`。bash 一律 `kind=SHELL`，`is_verification` 沿用现有
`_VERIFY_HINTS` 子串表（原样搬移，保证 ActivityKind 派生等价，见 §3.3）；
`workspace_effect` 与 `retry_safety` 按命令剖析：

```
1. 提取命令头：剥离 env 前缀（VAR=val）、cd <dir> &&、路径前缀，取第一个 token；
2. 命中【已知只读命令表】（pwd/ls/cat/type/head/tail/find/grep/rg/git status|diff|log|show/…）
   且整条命令无输出重定向到文件   → effect=NONE,      safety=SAFE
3. 命中【已知写盘命令表】（rm/mv/cp/mkdir/touch/tee/sed -i/chmod/chown/git commit/
   npm|pip|uv install 及等价物…），或存在**指向文件目标**的输出重定向（见下方置信规则）
                                  → effect=DEFINITE,  safety=UNSAFE
4. 其余一切未知命令               → effect=POSSIBLE,  safety=UNKNOWN   ← 默认值
```

**重定向判定的置信规则**（吸取 Observer 校准教训——`2>&1`、`2>/dev/null`、甚至
`python -c "print(1 > 0)"` 都含 `>`，裸字符串匹配误报率过高）：
- `2>` / `&>` / `2>&1` / `>/dev/null` / 目标为 `/dev/null` 的重定向 **不计** 写盘证据；
- 仅"裸 `>` 或 `>>` + 非 /dev/null 目标"才作为 DEFINITE 证据；
- 疑难/歧义一律落回 POSSIBLE。**错误方向的代价不对称**：把只读命令误判 DEFINITE 会污染
  Tracker 的 dirty 标记（POSSIBLE 不污染），因此规则整体向"少判 DEFINITE"倾斜。

**明确声明**：bash 剖析是启发式，允许漏报（写盘判成 POSSIBLE），POSSIBLE 本身就是
"可能有副作用"的正确表达——这正是引入它的意义：**不再把未知命令抹成零副作用**，
但也不假装字符串剖析能给出真相。Observer 的既有判定不消费 bash 的 effect（§3.3），
因此剖析精度只影响 Tracker 记录的丰富度，不影响任何现有行为。

### 3.3 统一入口与派生（评审意见 3：消灭重复分类表）

```python
# core/actions/semantics.py —— 唯一入口
def profile_action(tool_name: str, params: Mapping[str, object]) -> ActionSemantics: ...
```

**导入方向铁律**：`core/actions/` 不得 import `core/events/` 的任何类型（状态层不依赖事件层）。
因此"语义 → 消费方视图"的派生函数放在**消费方模块内**，输入是 `ActionSemantics`：

- **ActivityKind 派生**（`core/events/activity.py::classify_tool` 重写为薄封装）：

  ```
  is_verification                 → VERIFYING
  kind == PLAN                    → PLANNING
  kind == READ                    → EXPLORING
  其余（WRITE/SHELL/COMM/OTHER）  → EXECUTING
  ```

  等价性论证：bash 命中 `_VERIFY_HINTS` → VERIFYING ✓；bash 未命中 → SHELL → EXECUTING ✓；
  read 工具 → READ → EXPLORING ✓；plan 工具 → PLAN → PLANNING ✓；`write_file` 与未知工具 →
  EXECUTING ✓。**护栏测试**：随机/全量参数组合下，新旧 `classify_tool` 输出逐项相等。

- **Observer 派生**（`core/events/observer.py`，行为锁死）：
  - "改动过工作区"的判定谓词改为 `profile_action(...).kind is ActionKind.WRITE`——
    即**只有结构化写工具**。bash 即使剖析为 `DEFINITE` 也**不进入**该判定。
    原因照抄 `_MUTATING_TOOLS` 注释：阶段语义（EXECUTING 含一切 bash）和命令字符串
    判写盘（`>` 误报）两条路都已被真实校准证伪，precision 1.00 的结论不回退；
  - "验证过"判定改为 `sem.is_verification`（与旧 `classify_tool(...) is VERIFYING` 等价）；
  - **护栏测试**：派生谓词的判定集合与旧 `_MUTATING_TOOLS = {"write_file"}` 完全相等；
    Observer 全部既有测试不改一行、原样通过，不通过即回滚。

- **Tracker**：`on_tool_finished` 内部调 `profile_action` 取画像，按 §3.4 记录。
- **Eval**：trace_analyzer 的失败链/验证判定继续**离线独立计算**（§3.6）；语义表仅作为
  对账时的参照实现引用，不形成第二张分类表。

### 3.4 ActionSemanticsTracker（`core/actions/tracker.py`，默认开启，只记录）

```python
class ActionSemanticsTracker:
    """随 run 维护动作语义状态；Phase 3 只记录与查询，不设阈值、不干预。"""

    def on_tool_started(self, tool_name: str, params: Mapping, tool_use_id: str) -> None: ...
    def on_tool_finished(self, tool_use_id: str, ok: bool, error_class: str | None) -> None: ...

    # —— 只读查询（供 Recovery 下一阶段消费；Phase 3 运行时无任何调用方） ——
    def strict_failure_streak(self) -> int: ...            # 严格连续失败次数
    def signature_history(self) -> Mapping[tuple[str, str], int]: ...  # failure signature 计数
    def mutated_without_verify(self) -> bool: ...           # A2 查询
    def snapshot(self) -> SemanticsSnapshot: ...            # 落盘/事件用
```

**失败维度（评审意见 4：两个正交维度，缺一不可）**：

1. **严格连续失败次数** `strict_failure_streak`：
   按调用去重（同 `tool_use_id` 的 invoke 内部重试只计一次，与 Observer 同款守卫），
   任何一次成功的工具调用即清零。回答"现在是不是正在连败"。
2. **failure signature 历史** `signature_history`：
   键 = `(tool_name, error_class)`；维护最近一段动作（有界滑窗，默认最近 50 次失败调用，
   超出淘汰）内的 signature 计数，**不要求连续**。回答"这个 run 是不是一直在用同一种方式
   撞同一堵墙"——即使中间夹杂成功或其他失败（严格链已被打断，但模式仍是病态的）。

   两个维度互补：严格链对"成功打断"敏感，signature 历史对"间歇性重复失败"敏感；
   Recovery 下一阶段用哪个、阈值多少，是它自己的决策，Phase 3 不预设。

**mutate→verify 状态机**：
- 任一 `workspace_effect == DEFINITE` 的调用**成功** → `dirty = True`
  （含结构化 WRITE 与高置信 bash 写盘；快照中分列 `structured_mutations` / `shell_definite_mutations`，
  供 Recovery 将来选择口径——Tracker 采用超集口径是因为 A2 问的是"工作区真的被改过吗"，
  不受 Observer 呈现口径约束）；
- `dirty` 之后任一 `is_verification == True` 的调用成功 → `verified_since_mutation = True`；
- 再次出现 DEFINITE 成功 → `verified_since_mutation` 重置（验证必须在最后一次改动之后）；
- POSSIBLE **不**置 dirty（剖析是启发式，POSSIBLE 不足以作为"已改动"证据）。

**接线**（可选 loop 协作者，同 `permission_manager`/`compactor` 约定）：
- `loop.py` 工具执行前/后各一个调用点（与 Recovery §4 的 A1 挂载点相同）；
- 终止分支 `mark_success()` 前一个调用点（A2 查询用）；
- tracker 为 None 时零开销、零行为差异。

### 3.5 事件与持久化（评审意见 7、8）

- `SemanticsSnapshotEvent` 定义在 **`core/actions/snapshot.py`**（不进 `core/events/`——
  它是语义层的观测产物，不是事件层的新成员；仍沿用旁路惯例：不在 bus Event 联合里、
  envelope 是 dict 泛型、只在 `app.py` 接线、不进 WIRE_PROTOCOL.md）。
- 发布时机：run 结束时发一条 snapshot（`strict_failure_streak`、`signature_history`、
  `dirty`、`verified_since_mutation`、`structured_mutations`、`shell_definite_mutations`）。
- **用途边界（评审意见 7）**：只服务两件事——可观测性记录与 Eval 对账（§3.6）。
  **任何运行时决策路径（loop/runner/permission/ Recovery 未来触发器）不得读取该事件**；
  Recovery 未来消费的是 Tracker 的实时查询接口，不是事件。在 `snapshot.py` 模块 docstring
  与事件类注释中写死这条边界。

### 3.6 Eval：离线权威 + 运行时对账（修正 v0 的"切到运行时数据"）

**评分口径不变是硬约束**，因此：

1. **Offline trace analyzer 继续独立计算**：`_consecutive_failures` / `verified_after_edit`
   保持现状，是**唯一评分依据**。trace 里没有 `semantics.snapshot`（旧 trace、异常中断的 run、
   tracker 被禁用的 run）**必须仍可完整离线评测**——snapshot 缺失不是错误、不降级、不影响任何分数。
2. **Runtime snapshot 只是第二数据源，用于一致性对账**：
   - 对账逻辑放在独立的对账工具/测试夹具中（`evals/kama_eval/` 侧新增，
     不触碰 `trace_analyzer` 的评分路径）；
   - 对**双方都存在**的 run：离线计算结果与 snapshot 字段必须一致；
     不一致 → 输出对账告警（说明语义实现或离线分析有 bug），**但不改变该 run 的评分**；
   - 对账结果作为观测指标记录（漂移率），用于 Phase 3 验收期间人工审阅。

**与 v0 的差异**：v0 说"trace_analyzer 切换到运行时数据"，隐含"评分依赖 snapshot 存在"，
违反"无 snapshot 的异常 run 仍必须可离线评测"——异常 run 恰恰是最需要评测的对象。
v1 把方向反过来：离线是权威，运行时是对账源。

### 3.7 配置（评审意见 4：不设阈值）

```toml
[actions]
enabled = true    # tracker 默认开启（纯记录、无干预、等价性测试兜底）；干预开关留给 [recovery]
```

- **没有任何阈值键**。Recovery 阶段的阈值（若需要）放 `[recovery]`，届时再登记。
- ⚠️ `config.py::_apply_toml` 对未知键硬 SystemExit，须同步登记 `[actions]` 白名单
  （Recovery §6 已踩过）。

---

## 4. 交付物与测试

| 交付物 | 护栏 |
|---|---|
| `core/actions/{__init__,semantics,shell,tracker,snapshot}.py` | 语义模型单元测试（四属性正交性、bash 剖析方向性：未知命令必 POSSIBLE、`2>&1`/`/dev/null` 不算写盘证据、错误类不同不清零、成功打断、verify 后再 DEFINITE 重置） |
| `profile_action` 统一入口 + activity/observer/evals 改派生 | ① `classify_tool` 新旧输出逐项相等；② Observer 派生谓词判定集合 == `{"write_file"}`；③ **Observer 全部既有测试不改一行原样通过，不绿即回滚** |
| loop/runner 接线（可选协作者，默认开启） | **等价性测试**（同一输入跑 tracker=None 与 tracker=启用 两遍）：① assistant messages 逐条等价；② 既有全部行为事件序列等价；③ 允许且仅允许额外出现 `semantics.snapshot` 事件，比较时**排除**该类型 |
| `SemanticsSnapshotEvent` + evals 对账工具 | 对账为**只读旁路**：无 snapshot 的 trace 评分结果与改造前完全一致（回归用例）；双源都存在时不一致只告警不改分 |
| `[actions]` 配置白名单 | 未知键 SystemExit 行为对其他段不变 |

---

## 5. 模块布局（评审意见 8）

```
core/actions/
├── __init__.py
├── model.py        # 三个枚举 + ActionSemantics 数据类（独立成模块避免 semantics ⇄ shell 循环导入）
├── semantics.py    # profile_action 唯一入口（model 的公开类型由此再导出，API 不变）
├── shell.py        # bash 命令剖析（只读/写盘命令表、重定向置信规则、VERIFY_HINTS 搬移）
├── tracker.py      # ActionSemanticsTracker（严格链 + signature 历史 + mutate→verify）
└── snapshot.py     # SemanticsSnapshot / SemanticsSnapshotEvent（旁路事件，含用途边界声明）

core/events/        # 不新增文件
├── activity.py     # classify_tool 重写为 profile_action 的派生（输出不变）
└── observer.py     # _MUTATING_TOOLS 删除，改用派生谓词（判定集合不变）
```

导入方向：`core/events/* → core/actions/*` 单向；`core/actions/` 不 import `core/events/`。

**实现期补充裁定（2026-09-11 编码时确认）**：
- `SemanticsSnapshotEvent` 发布时机：`run.finished` **之前**——既有 Observer 端到端测试
  锁定 `run.finished` 是事件流末尾，snapshot 作为额外事件不得改变原始事件相对次序；
- loop 终止分支调用点落实为 `note_run_finishing()`（记录触达事实进快照的
  `finish_notified` 字段）；Recovery 阶段在同一位置消费 `mutated_without_verify()`；
- `max_tokens` 合成分支（工具从未真正执行）不进入 Tracker 记录。

---

## 6. 设计不变量核对（修订完成后自检）

| 不变量 | 是否满足 | 依据 |
|---|---|---|
| **Phase 3 只记录语义，不做干预** | ✅ | Tracker 无任何写回/注入/中断路径；查询接口在运行时无调用方；无阈值配置；等价性测试强制 Agent 行为逐字节不变；**`RetrySafety` 只存储、不消费**——运行时零读取路径（§3.1"RetrySafety 边界"） |
| **Observer 现有行为和阈值不改变** | ✅ | 检测规则、阈值、诊断结构全部不动；仅把 `_MUTATING_TOOLS` 换成等价派生谓词（判定集合 == `{"write_file"}`，护栏测试锁死）；bash 的 POSSIBLE/DEFINITE 剖析**不进入** Observer 判定；`DEFAULT_REPEAT_THRESHOLD=3`、`min_mutations=1` 原样保留 |
| **Recovery Controller 可以直接消费这些语义** | ✅ | A1 需要的失败链现成两份：`strict_failure_streak()`（严格）+ `signature_history()`（模式级）；A2 需要的 `mutated_without_verify()` 终止分支内实时可查；`RetrySafety` 为将来的自动重试决策预留；消费入口是 Tracker 实时查询而非事件（snapshot 事件明确排除在决策路径外） |
| **当前 Result + Trace Eval 评分口径不改变** | ✅ | 离线 trace analyzer 仍是唯一评分依据且零改动；snapshot 只进独立对账工具；无 snapshot 的 run 评分路径与改造前逐字节一致（回归用例锁定） |

---

## 7. 已裁定事项（v0 开放问题关闭记录）

| v0 问题 | v1 裁定 |
|---|---|
| Q1 模块位置 | `core/actions/`（含 snapshot 事件定义），导入方向单向（§5） |
| Q2 bash 写盘算不算 MUTATING | 问题本身在正交模型下消解：bash 是 `SHELL + effect∈{NONE,POSSIBLE,DEFINITE}`；Observer 的"改动"判定保持结构化写工具口径不变，bash effect 只进 Tracker 记录（§3.2/§3.3） |
| Q3 tracker 默认开还是关 | 默认开；等价性测试口径：messages 等价 + 既有行为事件等价 + 排除 `semantics.snapshot`（§4） |
| Q4 trace_analyzer 是否切到运行时 snapshot | **不切**。离线是唯一评分权威，snapshot 仅对账；无 snapshot 仍可评测（§3.6） |

---

## 8. 与路线的关系

```
[已完成] Phase 2 Planning State + 双维度评测（三场景族端到端验证通过）
[本方案] Phase 3 Action Semantics Layer（v1）    ← 你在这里，待拍板
   ↓ 交付 strict_failure_streak / signature_history / mutated_without_verify / retry_safety
[下一阶段] Recovery Controller（RECOVERY_CONTROLLER_DESIGN.md §4 触发器选型 → H0/H1）
```

注意：Recovery 的 13D/13E 前置实验目前被 **DeepSeek 余额（402）阻塞**，与 Phase 3
实现互不阻塞——Phase 3 完成后 Recovery 拿到的就是现成触发器，且多出 signature 历史
与 retry_safety 两个 v0 没有的决策输入。
