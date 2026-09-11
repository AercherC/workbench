# Kama Agent Phase 2 方案审查报告
## Planning State / Task Tracking Layer

> 审查日期：2026-09-11
> 审查方式：逐条核对方案第 3 节"当前代码问题"与实际源码；对照 LangChain DeepAgents TodoListMiddleware、OpenHands SDK TaskTracker、OpenAI Codex update_plan 的公开实现验证设计借鉴点。
> 结论：**方案方向正确、范围克制，建议执行**；下文给出 13 项落地修正建议与 4 个待拍板问题。

---

## 1. 结论摘要

| 维度 | 评价 |
|---|---|
| 现状诊断（方案 §3） | **全部属实**，且还有 2 个方案未提到的问题（见 §3） |
| 参考项目借鉴（方案 §2） | 与三家实现核对一致，"借鉴/不采用"的取舍判断合理 |
| 架构方向（PlanState 一等状态） | 与 LangChain PlanningState / LangGraph checkpoint 同构，正确 |
| 范围控制（§10 不做事项） | 边界清晰，同意全部四条"不做" |
| 落地细节 | 有 13 处需要补充定义或修正（见 §5） |

---

## 2. 现状核实：方案诊断 vs 实际代码

方案 §3 的三条诊断**逐条属实**：

| 方案诊断 | 代码证据 | 核实 |
|---|---|---|
| Task 与 AgentLoop 脱节 | `runner.py:196` 创建 `TaskManager(run_path/".tasks")`，仅传给 `_build_registry`（runner.py:122-129）里 4 个工具；`loop.py` 中无任何 plan/task 引用 | ✅ |
| `_clear_dependency` 丢失历史 | `manager.py:94-95` completed 时调用；`manager.py:115-125` 把 completed_id 从其他任务 `blocked_by` 中**物理删除**，依赖关系不可追溯 | ✅ |
| 状态迁移无约束 | `manager.py:90-94` 对 status 只做枚举校验后直接赋值，`pending→completed`、`completed→pending`、`blocked→in_progress` 均放行 | ✅ |

补充核实的支撑事实：

- **plan 注入点天然存在**：`loop.py:73` 每次调用 LLM 前执行 `system=context.system_prompt()`，system prompt 是每步重建的。这意味着 PlanState 渲染进 system prompt 后：① 每步自动新鲜；② `compactor.py` 只替换 `context.messages`、不动 system prompt → **计划天然免疫压缩**，比 OpenHands 靠"压缩摘要里保留 TASK_TRACKING 段落"的方案更强。
- **存储无原子性**：`manager.py:48-50` 用 `path.write_text` 直写；一次 `update(completed)` 连写多个文件（自身 + 所有引用者），中途崩溃会留下不一致状态。
- **工具顺序执行**：`loop.py:98-104` 对同一批 tool_calls 是顺序 `await`，PlanManager 不需要并发锁；单文件原子写只为防崩溃。

---

## 3. 方案未提到的两个现状问题（建议并入 Phase 2）

1. **🔴 task_* 工具会弹权限审批**。`policy.py:52-58` 的 `DEFAULT_POLICIES` 只登记了 bash/write_file/read_file/list_dir/note_save，未登记任何 task 工具；`policy.py:62` 兜底 `_UNKNOWN_TOOL_DEFAULT = ASK`。生产 daemon 持有 PermissionManager → **每次 task_create/task_update 都会打断用户**。`task_plan` 上线必须显式登记 ALLOW，建议顺带把 task_update/task_list/task_get 一起登记。
2. **TaskManager 零测试覆盖**。`tests/unit/` 无任何 task 相关测试文件。方案 §11 的测试 Gate 是从零建，正好补上。

---

## 4. 开源参考对照验证（方案 §2）

### 4.1 LangChain DeepAgents TodoListMiddleware
- 官方文档确认：`TodoListMiddleware` 提供 `write_todos` 工具，任务支持 `pending/in_progress/completed` 三态，**持久化在 agent state**；v0.7 起改为 opt-in。
- 社区源码分析确认：中间件维护 `PlanningState`（AgentState 子类，`todos` 通道无 reducer → **全量替换更新**），并注入 system prompt 教 LLM 何时规划。
- **与方案对应**：方案 §7.1 的 `task_plan`（一次提交完整计划）= Codex/LangChain 的全量替换语义；方案 §8 的 system prompt 注入 = 同款手法。Kama 增加 `depends_on` 依赖图是三家中最强的，"不采用简单 todos 列表"的判断成立。

### 4.2 OpenAI Codex update_plan
- 官方 Prompting Guide 确认工具定义：`"At most one step can be in_progress at a time."`，状态同为三态。
- Codex 系统提示要求"始终恰好一个 in_progress，全部完成才允许清零"。
- **关键印证**：Codex 的纠错路径就是**重新调用 update_plan 全量替换**（允许任意改状态）——这正好回答了方案 §3.3 的一个隐含矛盾：**如果 completed 是终态，LLM 发现已完成任务做错了怎么办？** 答案：`task_plan` 重规划就是合法的重开通道，不需要 `completed→pending` 迁移。建议把这一点写进工具 description。

### 4.3 OpenHands SDK TaskTracker
- 官方 SDK 确认 `TaskTrackerTool` 是一等工具；其系统提示明确要求"condensation 之后继续使用 task_tracker / 检查摘要中的 TASK_TRACKING 段落"——即 OpenHands 需要靠**提示词约定**在压缩后找回计划。
- **与方案对应**：Kama 把 plan 放 system prompt 每步重建，压缩免疫是结构性的，不靠提示词自觉。方案 §2.4 借鉴 LangGraph "state 独立于消息" 正确，plan.json 独立于 thread/meta.json 落地即可。

---

## 5. 落地修正建议（13 条）

### 语义类

**R1. `task_plan` 重入语义必须定义**（方案未提）
建议采用 Codex 语义：允许重复调用 = **全量替换**，`version += 1`；首次发 `plan.created`，其后发 `plan.updated`。旧计划历史天然保存在 events.jsonl，无需另存。若选"仅允许一次"，LLM 中途想调整计划就没有出路，不推荐。

**R2. 单 active 约束由 runtime 拒绝，而非静默改写**
第二个任务请求 `in_progress` 时返回结构化错误（附当前 active task id），让 LLM 自己决定先收尾谁。不要自动切换——那是 Python 替代 LLM 决策，违反 §1.1。

**R3. 状态机取最小约束**
建议唯一禁令：**completed 为终态**（completed→pending/in_progress 拒绝）。`pending↔in_progress→completed` 全放行（含 pending→completed，避免琐碎任务忘了标记 in_progress 被卡住）。方案 §11 Gate 只测 completed→pending FAIL，与此兼容。

**R4. not-ready 启动拒绝 + 环检测**
`depends_on` 永久保留后，`task_update → in_progress` 时若有未完成依赖 → 拒绝并列出未完成依赖 id。环检测在 `task_plan` 创建时执行（Gate 已含 Task1↔Task2 用例）。

**R5. `current_task_id` 只由 in_progress 驱动，不自动推进**
进入 in_progress 时设置，completed 时清空。渲染时可附"下一个 ready 任务"作派生提示（信息，非强制）。

### 结构类

**R6. ExecutionContext 用 renderer 闭包解耦，不要 import task 模块**
`context.py` 目前是零依赖纯 dataclass，值得保持。建议 runner 里构造：
```python
context = ExecutionContext(..., plan_renderer=plan_manager.render_compact)
```
`system_prompt()` 末尾追加 `## Current Plan`。**loop.py 可零改动**。

**R7. 渲染节流**
plan 大会膨胀每一步的 system prompt。建议：completed 任务只留计数（`3/7 completed`），非 completed 任务渲染 subject + completion_criteria，设任务数上限（如 20）。

**R8. 兼容旧数据 + 删干净 blocked_by**
`Task.from_dict` 同时接受 `depends_on` 与旧 `blocked_by`（旧 run 数据不炸）。工具层：**删除 task_create**（被 task_plan 取代，防止绕过 plan 整体性制造孤儿任务）、保留 task_get、task_update/task_list 按方案升级；`task_update` 的 `add_blocked_by/remove_blocked_by` 参数随 blocked_by 一起删除。

**R9. 权限登记**：`task_plan/task_update/task_list/task_get` 显式登记 `DEFAULT_POLICIES = ALLOW`（顺带修复 §3.1 的存量摩擦）。skills/agents 的 allowed_tools 白名单如引用 task_* 需同步补 task_plan。

**R10. 事件遵循 activity/observer 先例**
plan 事件定义在 `core/events/plan.py`，**不进 bus/commands 的 Event 联合**（envelope 本就是 dict 泛型），PlanManager 持 bus 引用直接发布（PlanManager 在 runner 构造，bus 可得），WIRE_PROTOCOL.md 不更新。发事件点：`plan.created/updated`（task_plan）、`task.started/completed`（task_update 状态迁移成功时）。

**R11. 存储原子性细节（Windows）**
`write plan.json.tmp → fsync → os.replace`。Windows 无法 fsync 目录，此风险级别可接受。**corrupted plan.json 的恢复策略要定义为"空计划起步 + warning"，不能 crash run**——参考既有教训：daemon 主流程路径上不能有会被环境问题拖死的环节。

### 影响面类

**R12. KamaEval 影响评估**
PlanManager 在 runner 构造后，eval 隔离 workspace 会出现 `.tasks/plan.json`——无害，但若 eval 用例对 workspace 文件结构有断言需提前确认。evals/ 本身无需改动。

**R13. 子 agent 隔离确认**
SpawnAgentTool 子 run 有独立 run_path → 独立 plan.json，天然隔离，无需额外工作；只需确认 spawn 白名单机制下 task_plan 可按需开放。

---

## 6. 落地接线点清单

| 改动 | 文件 | 说明 |
|---|---|---|
| 新增 | `core/task/plan_model.py` | PlanState / Task（含状态机、is_ready、环检测） |
| 新增 | `core/task/plan_manager.py` | load/save/validate/render + 事件发布 |
| 废弃 | `core/task/manager.py` | 过渡期保留 or 直接删（task 工具同步改） |
| 新增 | `core/tools/builtin/task_plan.py` | 全量创建/替换计划 |
| 修改 | `core/tools/builtin/task_update.py`、`task_list.py` | depends_on 语义 + 图标列表 + Current 标注；删 task_create |
| 修改 | `core/runner.py` | 构造 PlanManager、注入 renderer、registry 增删 |
| 修改 | `core/context.py` | `plan_renderer: Callable[[], str] \| None` 字段 + system_prompt 追加 |
| 不改 | `core/loop.py` | 走 renderer 方案后零改动 |
| 新增 | `core/events/plan.py` | plan.created/updated、task.started/completed |
| 修改 | `core/permissions/policy.py` | 登记 ALLOW |
| 新增 | `tests/unit/test_plan_state.py`（等） | 见 §7 |

---

## 7. 测试 Gate 补充（在方案 §11 之上）

方案 Gate 已覆盖模型序列化、状态机正反例、依赖就绪/环、崩溃恢复/坏 JSON/原子替换、AgentLoop 端到端事件断言，充分。补三条：

1. **坏 JSON 起空计划**：corrupted plan.json → PlanManager 正常构造、返回空计划、log warning、run 不挂（R11 的行为契约固化）。
2. **task_plan 替换语义**：重复调用 version 递增、旧任务被替换、事件序列 created→updated（R1）。
3. **单 active 拒绝**：第二个 in_progress 返回错误且含当前 active id（R2）。

---

## 8. 待拍板问题（4 个）

| # | 问题 | 建议 |
|---|---|---|
| Q1 | `task_create` 是否删除？ | 删（R8：防止孤儿任务绕过 plan 整体性） |
| Q2 | `task_plan` 允许重复调用吗？ | 允许，Codex 式全量替换（R1） |
| Q3 | plan 渲染含 description 全文吗？ | 否，只 subject + completion_criteria（R7） |
| Q4 | `PlanState.status` 取值集？ | 方案未定义；建议 `active/completed` 二态（计划无草稿态，创建即生效） |

---

## 9. 完成标准复核（方案 §12）

六条 PASS 条件与本报告建议合并后均可在 Phase 2 内达成；"进入 Phase 3 Action Semantics 而非直接 Recovery"的排序判断正确——没有可执行的 action 语义，Recovery Controller 只能盲重试。
