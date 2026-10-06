# Phase 7B-R3：Worker Exit Attribution

## 范围

R3 只观察 evaluator 与 worker wrapper 的退出链路，不修改 Agent/Core 行为、题本、hidden tests、`max_steps` 或 timeout policy。`INFRA_ABORT` 保持不进入 capability failure 统计。

链路为：父 evaluator 启动 worker → worker 运行 AgentRunner 并持久化事件/checkpoint → worker 返回 result → 父 evaluator 读取并归档 result。R3 的诊断字段属于 evaluation/worker diagnostics，不参与 reward 或能力判断。

## 直接归因

`attribution.json` 中的 `direct_attribution` 只表达可观察的退出链路：

- `worker_wrapper_failure_after_terminal`：worker 已有 `run.finished`，随后 wrapper 记录了异常并以非零状态退出。
- `worker_wrapper_failure_before_terminal`：worker 记录了异常，但没有可见 `run.finished`。
- `process_abnormal_exit_after_terminal`：有非零退出与 `run.finished`，但没有可取得的 worker exception。
- `process_abnormal_exit_unknown`：非零退出且没有终态事件，底层原因未知。
- `evaluator_worker_spawn_failure`：父 evaluator 启动 worker 失败。
- `evaluator_result_collection_failure`：worker result 不存在、损坏或无法被 evaluator 读取。
- `wall_timeout_process_termination`：父 evaluator 到达 trial wall deadline 并请求终止；这不是底层 root cause。

`root_cause` 仍独立保守记录。活动 phase、最后事件和接近 timeout 只能作为证据，不能单独推出 provider、Agent 或题目难度结论。

## 验收

新鲜代表性 trial 应在 `worker_exit.json` 中同时保留：worker exit code、termination reason、exception type/message（脱敏）、stderr tail（脱敏）、`run.finished` 及 status/reason/steps、durable checkpoint terminal status、worker result 存在性和 evaluator result read 状态。若这些事实仍不能解释底层异常，报告必须保留 `UNKNOWN`，不得猜测。

## 代表性验证

HC01 的第一轮 fresh trial 直接观察到：`returncode=1`、`worker_nonzero_exit`，worker 已写入 `run.finished=success` 和 `terminal_finalized=true`，但 result 未被 evaluator 读取；stderr 给出 `TypeError: ExecutionDiagnostics.stop() got an unexpected keyword argument 'execution_outcome'`。这属于 worker wrapper failure after terminal，不是 Agent capability failure。

修正诊断调用的参数映射后，同一 HC01 fresh rerun 成功完成并获得 `FULL/SCORED`。这验证了归因链路和最小诊断修复；它不构成 HC-v2 难度校准证据。
