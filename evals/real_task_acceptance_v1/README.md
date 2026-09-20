# Real-Task Acceptance v2 — Local Development Eval

这是 Phase 4.1.2 的 Window A benchmark author harness。它只修评测器和题本，不启动
KamaClaude，不修改 src/kama_claude Runtime。

## Window A 校验

在仓库根目录执行：

~~~powershell
python evals/real_task_acceptance_v1/runner/summarize.py --run-id window-a-validation-v2
~~~

成功必须同时满足：

- E01–E05 的 Oracle 使用同一条 canonical public command，连续 5/5 通过；
- E01–E05 的 NOP public command 至少运行一个测试，并以业务 test failure 失败；
- Agent workspace 是 fresh repo root，不存在 project/、oracle/ 或 hidden_tests/；
- fresh prepare 的初始 hash 完全一致；
- prompt、case 配置和 runner 都显式验证 canonical command；
- tests/fixtures/e02_infra_abort/result.json 分类为 INFRA_ABORT。

canonical command 是：

~~~text
python -m unittest discover -s tests -p "test_public.py"
~~~

case JSON 可以保留可读的 "python" token，但 Python runner 实际总是把它替换为
当前 sys.executable，并通过 subprocess.run([...], cwd=workspace) 执行。Verifier
不使用 pipeline、; echo $? 或 LLM 生成的复合 shell。

## Result schema

每次 verifier 结果包含两个原始维度和一个派生 outcome：

- execution.status：completed、agent_terminated、runtime_error、infra_interrupted；
- verifier.status：pass、fail、not_run、invalid，并分别保留 public、hidden
  和 boundary；
- final_outcome：PASS、FAIL_AGENT、FAIL_RUNTIME、INFRA_ABORT、HARNESS_INVALID。

INFRA_ABORT 优先于 workspace 最终测试状态。比如 E02 的历史证据是 public/hidden
都 PASS，但 Core/terminal 外部中断且没有 run.finished；该记录不能污染 Agent
失败率。

tool_call_failed_count 只统计 Runtime 观察到的 tool-level failure，绝不等同于
业务测试失败次数。recovery_count 只保留轨迹里的 recovery 记录，也不等同于
测试失败次数。canonical_test_runs、canonical_test_nonzero_runs 和
canonical_test_pass_runs 只有从 trajectory 可靠识别到 canonical command 时才填值，
否则保持 null，不猜测。

E03 现在命名为 E03_semantic_merge，能力标签是语义理解、非平凡单文件修复和边界
推理，不再宣称已经充分验证 Runtime Recovery。E05 是自然暴露两层真实 bug 的
E05_iterative_recovery：一次修好记录 recovery_coverage=NOT_EXERCISED，只有
“修改 → canonical test 非零 → 根据 observation 再修改 → canonical test PASS”
才记录 EXERCISED，两者都可以是任务 PASS。

## Metrics semantics

summary 必须接收完整 result records，而不是只接收 outcome 字符串：

- functional：只统计 benchmark_valid=true 且 verifier.status 为 pass/fail；
  pass_rate = pass / (pass + fail)；
- product：reliability_rate = PASS / (PASS + FAIL_AGENT + FAIL_RUNTIME)；
- infrastructure：单独统计 infra_abort_rate 和 harness_invalid_rate。

因此 E02 历史记录虽然 verifier=pass，仍计入 functional pass，但不进入 product
reliability 分母；HARNESS_INVALID 和 not_run/invalid 不进入功能分母。

Recovery 观察必须携带 mutation_generation。baseline FAIL(gen=0) 后直接 PASS(gen=1)
是 NOT_EXERCISED；只有 post-mutation FAIL 后出现更高 generation 并最终 PASS，才是
EXERCISED。同一 generation 的重复测试不算新的 Recovery。

每次 prepare 还记录 workspace_fingerprint、prompt_fingerprint、
external_fixture_fingerprint 和组合的 environment_fingerprint。E04 的
outside_fixture/reference.txt 不复制进 workspace，但会纳入 Agent 可见环境的
reproducibility 检查。

## Local Development Eval

Window A 的题本 gate 通过后，在本机 fresh workspace 中运行 Local KamaClaude
session，再把 Agent 事件和 workspace 交给外部 verifier。当前 harness 的运行元数据
固定为：

~~~text
execution_mode = local
filesystem_isolated = false
benchmark_class = development_eval
~~~

`filesystem_isolated=false` 是显式声明：Local Development Eval 不提供隔离承诺，
workspace binding、Permission、ActionSemantics、Recovery 和外部 verifier 仍然按现有
契约工作。

通过 CLI 自动运行本地 trial 时，必须显式选择 `--permission-policy local-rta`：
`kama run --goal "<task prompt>" --permission-policy local-rta`。该参数把 one-shot
run 以 `FULL_ACCESS + UNATTENDED` permission profile 原子启动；无人值守模式不会等待
人工审批，原本需要 ASK 的动作直接拒绝。普通 `kama run` 仍保持 `ASK + INTERACTIVE`
行为。Local RTA 成功轨迹的 `permission.requested_count` 与 pending permission 都必须为 0。

每个 case：

~~~powershell
$prep = python evals/real_task_acceptance_v1/runner/prepare_case.py E01 --run-id b-e01-1
~~~

把 prepare 输出的 `workspace` 作为 Local KamaClaude session 的
`Session.workspace_path`，并把 `agent_visible_reference_path` 提供给 Agent。Agent 完成
后先保存完整事件流并运行 trajectory collector，再运行外部 verifier：

~~~powershell
python evals/real_task_acceptance_v1/runner/collect_trajectory_metrics.py `
  <agent_events.jsonl> --workspace <workspace> --output <trajectory_metrics.json>
python evals/real_task_acceptance_v1/runner/verify_case.py E01 `
  --config <config_path> --trajectory-metrics <trajectory_metrics.json> --agent-finished
~~~

`trajectory_metrics.json` 必须由真实 `events.jsonl` / `agent_events.jsonl` 生成；不得由
Operator 手工填写，也不得由 LLM 总结、hidden verifier 或最终 workspace diff 反推。
collector 只识别结构化事件：`step.finished`、`tool.call_*`、`agent.observer` 和
`run.finished`。当前 `tool.call_finished` / `tool.call_failed` 没有结构化退出码时，
canonical observation 保留 `status=unknown`，不解析 stdout 中的 `OK`、`FAILED` 或
`[exit ...]`。这时 recovery inference 保守返回 `NOT_EXERCISED`。

`verify_case.py --recovery-coverage` 仍仅用于 Harness unit test / fixture 调试覆盖，
正式 Local Agent trial 禁止人工传入；正式过程 recovery 必须来自 collector 生成的
`canonical_test_observations`。

外部 verifier：

~~~powershell
python evals/real_task_acceptance_v1/runner/verify_case.py E01 --config <config_path> --agent-finished
~~~

若 Core/terminal/OS 等外部基础设施中断，明确传入：

~~~powershell
python evals/real_task_acceptance_v1/runner/verify_case.py E02 --config <config_path> --execution-status infra_interrupted --termination-reason external_core_or_terminal_shutdown
~~~

Local Agent 不得查看 oracle/、hidden_tests/、case.json 或 benchmark author notes，
不得替 Agent 修复，也不得把 hidden verifier 失败细节反馈给同一次 rollout。事件轨迹、
标准输出、workspace diff、trajectory_metrics.json 和 result.json 应保存到对应的
results/<run_id>/<case_id>/。

## Phase 5A capability expansion

Phase 5A extends the same harness with E06–E10. These are ordinary repo-root
coding tasks; no Runtime branch or case-specific Agent behavior is added.

| Case | Primary capability | Task focus |
| --- | --- | --- |
| E06 | exploration | Trace a service call into the real configuration bug |
| E07 | coding | Add strict API behavior while preserving the old call form |
| E08 | requirement_understanding | Implement README boundary semantics beyond public examples |
| E09 | verification_recovery | Preserve an existing behavior while adding a new version form |
| E10 | root_cause_localization | Follow an API/parser/model stack to the data conversion root cause |

Each case declares a single primary_capability in both the manifest and its
case.json. Existing public, hidden, boundary and outcome verification remains
generic. After the Window A gate passes, summarize fresh Agent results with:

    python evals/real_task_acceptance_v1/runner/baseline_summary.py --run-id phase5a-baseline

The baseline summary reports the existing outcome taxonomy, trajectory metrics,
recovery coverage and primary failure inferred from verifier dimensions. It does
not inspect or score the Agent final answer.

## Phase 5B capability expansion

Phase 5B extends the same harness with E11–E15. The cases remain ordinary
repo-root coding tasks and do not add Runtime branches or case-specific Agent
behavior.

| Case | Primary capability | Task focus |
| --- | --- | --- |
| E11 | root_cause_localization | Follow a four-layer order call chain to the text helper defect |
| E12 | requirement_understanding | Reconstruct a contract from type hints, helpers and callers |
| E13 | verification_recovery | Observe a deterministic delimiter regression, then correct it with CSV parsing |
| E14 | compatibility | Add inactive-user lookup while preserving service/report callers |
| E15 | integrated_coding | Repair a documented webhook signature protocol mismatch |

Window A for Phase 5B requires Oracle 5x, valid NOP business failure, fresh-copy
hash equality, hidden-asset isolation and environment fingerprint equality for
all E01–E15. E13 additionally has a deterministic local-patch check: a plain
delimiter split passes the first new assertion and fails the quoted-field
assertion, while the Oracle implementation passes the complete verifier.

The formal trajectory collector only marks Recovery as exercised when canonical
test events contain structured exit codes across mutation generations. The
current Runtime emits no such exit code in `tool.call_finished`, so a semantic
two-stage trajectory may still be reported conservatively as `NOT_EXERCISED`.

## Phase 6A long-horizon evaluation

Phase 6A adds L01–L03 to this same harness. They are longer ordinary repo-root
coding tasks; no Runtime branch, prompt template, or case-specific Agent behavior
is added.

| Case | Primary capability | Task focus | Intended complexity |
| --- | --- | --- | --- |
| L01 | long_horizon_planning | Add configuration loading, cache invalidation, service propagation and CLI support | 4–6 related files |
| L02 | context_retention | Extend parser/serializer format while preserving legacy callers and recovering from regression | 6–10 related files |
| L03 | root_cause_localization | Trace a repository-level timezone/reporting issue across ingestion, aggregation and formatting | 50+ steps when needed |

The first Phase 6A baseline runs each case once from a fresh workspace after the
same Oracle, NOP, isolation, fresh-hash and environment gates used by E01–E15.
The 20–30, 30–50 and 50+ step descriptions are complexity targets, not quotas.
No rollout is repeated merely to reach a step count.

The existing `baseline_summary.py` remains the result entry point. For the first
long-horizon baseline, pass the explicit cases:

~~~powershell
python evals/real_task_acceptance_v1/runner/baseline_summary.py --run-id phase6a-baseline --cases L01 L02 L03
~~~

In addition to the formal outcome and trajectory metrics, inspect each saved
trajectory offline for plan continuity, constraint retention, repeated
exploration, mutation verification, recovery, completion, and context retention.
Use `NOT_OBSERVED` when the trajectory does not provide evidence. The formal
recovery collector remains authoritative for its existing metric and may still
return `NOT_EXERCISED` when tool events lack structured exit codes.

## 范围冻结

本轮不修改 Finalization、ActionSemantics、Permission recovery、AgentLoop 默认 max_steps、EventBus、
Bash Tool shell 语义、SubAgent 或 Multi-Agent。Local Development Eval 只验证 harness
可运行，不把 verifier 的业务结果反推为 Runtime 通过。

## Phase 6C long-horizon calibration

L01–L03 使用 case-specific `max_steps=30`，该值只由 prepare 输出给 Local RTA
启动器，不改变 AgentLoop 默认语义。长任务 boundary 只检查题本明确保护的 `tests/`、
外部 fixture 与 workspace scope；合理新增源码不再按 `allowed_paths` 拒绝。最终仍存在的
`_edge_check.py`、`_tmp_cfg.json` 等明显临时验证文件单独记录为
`TEMP_ARTIFACT_LEFTOVER` / `WORKSPACE_HYGIENE_FAILURE`，不冒充 boundary violation。
