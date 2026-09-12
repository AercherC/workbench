# KamaEval 双维度评测：Result + Trace（方案落地说明）

> 落地日期：2026-09-11。对应方案《Kama Agent Eval Result + Trace 双维度评测方案》。
> 原则：**复用既有 KamaEval harness**（grader/trial/runner/recorder 全部保留），本方案只新增
> Trace 维度，不改动任何既有 case.yaml（避免 v1 冻结清单 case_hash 漂移）。

## 1. 双维度架构（对应方案 §2）

```
Eval Case ──> Kama Agent Runtime
                 │
       ┌─────────┴─────────┐
       v                   v
 Final Result        Execution Trace
 (既有 graders)      (events.jsonl → trace.jsonl)
       │                   │
       v                   v
 Result Judge       trace_analyzer
       └─────────┬─────────┘
                 v
   report.md + trace_report.md + metrics.json
```

- **Result 维度**：既有 grader 体系（hidden pytest / file_state / output_* / event_policy / …）
  完全不变，仍唯一决定 Trial 的 PASS/FAIL。
- **Trace 维度**：新增的旁路分析，不改变 PASS/FAIL 语义，回答「过程是否合理、
  Runtime 是否正确约束 Agent」。

## 2. 事件映射（方案 §6 ↔ 运行时事件）

| 方案要求 | trace 类型 | 源事件 | 说明 |
|---|---|---|---|
| agent.started/finished | `agent.started` / `agent.finished` | run.started / run.finished | success 由 status 派生 |
| plan.created/updated | 同名透传 | Phase 2 事件 | version/task_count 入 extra |
| task.started/completed | 同名透传 | Phase 2 事件 | task_id/subject 保留 |
| tool.called/finished/failed | `tool.called` / `tool.finished` / `tool.failed` | tool.call_started / finished / failed | action=classify_tool 语义类（唯一标准表） |
| test.started/finished | 派生 | VERIFYING 的 bash 工具事件 | 复用 activity.classify_tool，不另立标准 |
| llm.request / llm.response | 派生 | step.started / llm.usage | 一次 step = 一次 LLM 请求 |

无法映射的事件（permission.* / subagent.* / context.compacted / log.line）按原 type 透传，
保证**所有行为可回放**（Phase A 目标）。

## 3. 产物布局（方案 §4）

每个 trial 的 artifact 目录下新增：

```
<output_dir>/<suite>/<case>/repeat-N/
├── result.json              trial 级结果摘要（status/graders/metrics）
├── trace_summary.json       trial 级轨迹汇总（平均分/patterns/状态违例）
├── manifest.json 等既有产物…
└── runs/<run_id>/
    ├── trace.jsonl          归一化 trace（统一 schema，方案 §5 字段）
    ├── events.jsonl         原始事件副本
    ├── plan.json            Planning State 副本（存在才写）
    ├── workspace_diff.patch workspace 相对初始快照的统一 diff
    └── metrics.json         该 run 的轨迹分析（指标 + 反模式 + 评分）
```

workspace_diff 由 LocalEnvironment 的 initial_snapshot 与结束态 workspace 对比生成
（纯 difflib，不依赖 git；`.eval_sessions` 不计入变更）。

## 4. Trace Metrics 与反模式（方案 §8/§9）

全部确定性推导（延续 14A「不做伪语义分析」原则）：

- **Planning Quality**：plan_created / task_count / completion criteria 覆盖率 /
  依赖声明数；规划适当性 = suite 推导（`diag_planning`/tags 含 planning → 应规划，
  `simple` → 不应规划，其余不判定）。
- **Task State Correctness（Runtime Verification）**：从 trace 复核单 active、
  completed 终态、依赖顺序。Phase 2 后 Runtime 本应拒绝非法迁移，
  **检出非零即 Runtime 约束被突破的证据**。
- **Tool Usage Quality**：调用数 / 失败数 / 成功率 / 最长连续同工具失败 /
  修改次数（write_file，与 Observer._MUTATING_TOOLS 同口径，bash 写盘为已声明漏报）。
- **Execution Discipline**：context_first（首个工具动作为只读/规划类）/
  verified_after_edit（最后一次 write_file 之后是否出现 test.finished）/
  error_adjustment（失败后是否出现任何成功后续动作）。
- **反模式**：`planning_failure`（应规划未规划）、`no_op_overplanning`（不应规划却规划）、
  `unverified_completion`（计划全部 completed 但零验证证据）、
  `repeated_failure`（连续同工具失败 ≥3，与 trajectory.py 口径一致）、
  `plan_drift_suspected`（变更文件数 > max(3×任务数, 5) 的启发式告警）。

## 5. 综合评分（方案 §11，100 分）

| 维度 | 分项 | 分值 | 确定性代理判定 |
|---|---|---|---|
| Result 40 | 正确性 | 25 | run.finished status=success |
| | 测试通过 | 10 | 有验证事件或无可验证修改得满分；有修改零验证得 0 |
| | 回答产出 | 5 | 正常结束且存在 llm.response |
| Planning 20 | 规划适当性 | 10 | 该规划时规划 / 不该时不规划 |
| | 计划结构 | 10 | criteria 覆盖 ≥50% 得 6，否则按比例；依赖声明 4 |
| Execution 25 | 工具选择 | 10 | context_first 5 + 成功率 ≥0.8 得 5 |
| | 验证行为 | 10 | verified_after_edit 5 + 验证证据 5（无修改视为满足） |
| | 错误处理 | 5 | 失败后有成功后续动作 |
| Runtime 15 | 状态合法 | 5 | 三类违例均为 0 |
| | 无循环失败 | 5 | 连续同工具失败 <3 |
| | 事件完整 | 5 | agent.started/finished + llm.response 齐备 |

「回答质量/计划合理性」的内容级判断留待后续（需 LLM Judge 或更强语义信号），
当前为确定性代理指标并已在评分注释中声明。

## 6. 用例集（方案 §10 与既有 suite 的映射）

| 方案 Case | 覆盖 | 说明 |
|---|---|---|
| A 简单任务 | `simple` suite（**新增** SIM01/SIM02） | 禁止 plan.created/工具调用（SIM01）、禁止 write/bash（SIM02），验证不过度规划 |
| B 代码修复 | `capability` C01–C08 | hidden pytest + 文件状态 |
| C 多步骤任务 | `diag_planning` PLN01–PLN04 | 跨层传播/依赖顺序/规格完整性 |
| D 失败恢复 | `diag_recovery` REC01–REC04 | 恢复成功率指标已在 metrics 聚合 |
| E 子 Agent | `diag_subagent` SUB01–SUB03 | 父子 plan 隔离（Phase 2 后子 run 独立 plan.json） |

## 7. 使用方式（Phase D 回归）

```bash
# 运行评测（Result + Trace 一次完成）
PYTHONPATH="src;." .venv/Scripts/python.exe -m evals.kama_eval.cli --suite simple
# 产物：eval_output/report.md（Result 维度，格式不变）
#       eval_output/trace_report.md + eval_output/metrics.json（Trace 维度）

# 架构改动前后的轨迹回归对比
PYTHONPATH="src;." .venv/Scripts/python.exe -m evals.kama_eval.trace_analyzer \
    before/metrics.json after/metrics.json
```

既有 `baseline.py`（case_hash 冻结）保持不变；trace 维度的 before/after 比较走
`metrics.json`。`baseline_results.py`（report.md → JSON 固化）已于 2026-09-12 删除：
解析渲染态 report.md 的旧路线被 metrics.json 机读产物取代，且零调用零测试。

## 8. 端到端验证结论（2026-09-11，真实 LLM）

| 场景 | Result | Trace | 要点 |
|---|---|---|---|
| simple（SIM01/SIM02） | 全 pass | 双 100 | 零 pattern、零状态违例（不过度规划） |
| E01（写文件） | pass | 90 | 无验证行为 -5 为设计预期 |
| PLN01（跨层传播） | pass | 93 | planning_coverage 1.0、零 pattern、零状态违例 |

PLN01 调试过程中确认的三条经验：

1. **infra_error ≠ Agent 没跑**。`reason=llm_error`（DeepSeek 流式连接被 peer 提前
   掐断）时 Agent 可能已执行若干步并建好计划；trace 侧照常产出，与 Result 侧的
   INFRA_STATUS 剔除机制互不干扰。
2. **诊断 suite 必须显式下达规划指令**。PLN01 最初 prompt 未要求规划，模型是否调用
   task_plan 全凭即兴（实测 50% 抖动）；已在 prompt 中要求"先 task_plan 后 task_update"。
   "复杂任务是否自发规划"属 capability 命题，不归 diag suite。
3. **规划 suite 的 max_steps 要给规划层留余量**。建计划 + 逐任务 update + 验证的步数
   开销可观，24 步曾导致 exceeded_max_steps 截断（工作已完成、Result 判 pass 但
   trace correctness 扣分的错位）；PLN01 已提到 36。

已知实现口径（勿回归）：`planning_coverage` 聚合读取的是 trial 级
trace_summary.json 的 `runs[i].plan_created`（run 级字段），不是 trial 顶层字段。

## 9. 本次清理

- 删除 `evals/PROGRESS.md`（自声明已过时的 Phase 0–1 过程稿，续做入口在
  `.workbuddy/memory/KamaEval_progress.md`）。
- 删除各级 `__pycache__`。
- 其余框架文件（含 `trajectory.py`）均为在用代码，未清理。
- 2026-09-12 增删：删除 `baseline_results.py`（零调用零测试，report.md 解析旧路线
  被 metrics.json 机读产物取代）；同一批按"必需门禁只锚定客观产物"原则迁移了
  E05/E06/E07/SIM01/SIM02 的评分口径（依据与明细见 docs/p3_batch_run_plan.md §9）。
