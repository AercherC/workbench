# Kama Agent Phase 2 实施报告
## Planning State / Task Tracking Layer

> 实施日期：2026-09-11
> 依据：`PHASE2_PLAN_REVIEW.md`（审查报告，Q1-Q4 按建议项落地）
> 质量门禁：`ruff check src tests` ✅ · `mypy src`(strict) ✅ · `pytest tests` 197 passed ✅（其中新增 24 例）

---

## 1. 完成内容对照（方案 §12 PASS 条件）

| PASS 条件 | 状态 |
|---|---|
| PlanState 成为 Runtime 一等状态 | ✅ `plan.json` 单文件原子持久化，PlanManager 为唯一入口 |
| AgentLoop 可以看到当前计划 | ✅ 每步 LLM 调用的 system prompt 注入 `## Current Plan` |
| Task 依赖关系永久保存 | ✅ `depends_on` 不再物理删除，`is_ready` 动态计算 |
| 状态迁移可信 | ✅ completed 终态 + 单 active + 依赖就绪校验 |
| Observer 可以读取 plan 事件 | ✅ `plan.created/updated`、`task.started/completed` 已入 events.jsonl |
| 原有 Activity Layer 不受影响 | ✅ 仅 `_PLAN_TOOLS` 表 task_create→task_plan，测试同步 |

## 2. 代码变更清单

### 新增
| 文件 | 内容 |
|---|---|
| `core/task/plan_model.py` | `Task`/`PlanState`/`TaskSpec` dataclass；`ALLOWED_TRANSITIONS` 状态机（completed 终态）；`is_ready`/`incomplete_deps`；白灰黑 DFS `find_cycle`；`from_dict` 兼容旧 `blocked_by` |
| `core/task/plan_manager.py` | PlanManager：加载（坏 JSON→空计划+warning，不阻塞 run）、原子落盘（tmp+fsync+os.replace）、`create_plan`（全量替换，version 递增，环检测）、`update_task`（迁移校验/单 active/就绪校验/事件发布）、`format_list`、`render_plan`（completed 只留计数，上限 20 任务） |
| `core/events/plan.py` | `plan.created` / `plan.updated` / `task.started` / `task.completed` 四事件（沿用 activity/observer 先例：不进 bus Event 联合、Literal type 字段、WIRE_PROTOCOL.md 不含） |
| `core/tools/builtin/task_plan.py` | 一次提交完整计划 / 全量重规划（Codex update_plan 语义） |
| `tests/unit/test_plan_state.py` | 24 例：模型序列化/缺失字段/旧字段兼容、状态机正反例、依赖就绪/环/未知依赖/自依赖、崩溃恢复/坏 JSON/原子替换、单 active、current_task 生命周期、事件序列、渲染格式、工具集成、AgentLoop 端到端（system prompt 注入 + 事件断言 + 落盘恢复） |

### 修改
| 文件 | 变更 |
|---|---|
| `core/tools/builtin/task_update.py` | depends_on 语义；删 `add_blocked_by/remove_blocked_by`；新增 `result` 参数；错误消息带终端态/依赖信息 |
| `core/tools/builtin/task_list.py` | `[x]/[>]/[ ]` 标记 + depends 信息 + `Current:` 行 |
| `core/tools/builtin/task_get.py` | 改读 PlanState（含 result/completion_criteria） |
| `core/context.py` | 新增 `plan_renderer: Callable[[], str] \| None` 字段；`system_prompt()` 追加计划段落——**context 保持零领域依赖，loop.py 零改动** |
| `core/runner.py` | PlanManager 挂 bus+run_id 构造；registry 换 4 个新工具；ExecutionContext 注入 renderer |
| `core/subagent/tool.py` | 子 run 换 PlanManager（独立 plan.json）；子 context 注入 renderer；child bus 桥接后事件随之入父流 |
| `core/permissions/policy.py` | task_plan/task_update/task_list/task_get 显式登记 ALLOW（修复存量 ASK 摩擦） |
| `core/events/activity.py` | `_PLAN_TOOLS`：task_create → task_plan |
| `core/agents/builtin/planner.toml` | 白名单 task_create/task_update → task_plan/task_list |
| `core/skills/builtin/orchestrate.md` | 白名单 task_create → task_plan |
| `evals/kama_eval/agent/direct_subprocess.py` | DEFAULT_TOOL_WHITELIST 同步 |
| `tests/unit/test_workspace_binding.py`、`test_activity.py`、`test_observer.py` | 随接口迁移更新 |

### 删除
`core/task/manager.py`、`core/task/model.py`、`core/tools/builtin/task_create.py`（task_plan 全量语义取代；防止孤儿任务绕过 plan 整体性）

## 3. 关键设计决策（对应审查报告 Q1-Q4）

- **Q1 task_create 删除**：task_plan 是计划变更唯一入口。
- **Q2 允许重入**：重复 task_plan = 全量替换、version 递增；返工通道 = 重新规划（completed 终态的配套）。
- **Q3 渲染节流**：system prompt 里 completed 任务只计数（`1/3 completed`），未完成任务渲染 subject + completion_criteria + depends，上限 20 条。
- **Q4 PlanState.status**：`active/completed` 二态，全部任务完成自动收尾。

## 4. 遗留与后续

- **旧数据**：历史 run 的 `task_N.json` 保留在原 run 目录，新代码只读 `plan.json`，互不干扰；`Task.from_dict` 仍兼容 blocked_by 字段。
- **TUI 呈现**：plan 事件已入 events.jsonl 与 bus 桥接，TUI 渲染（如任务列表面板）留待 UI 迭代，事件契约已就绪。
- **Phase 3**：Action Semantics Layer——Recovery Controller 的前置；本层不做（遵循方案 §10）。
- **未提交**：按工作约定不主动 commit/push，待用户确认。
