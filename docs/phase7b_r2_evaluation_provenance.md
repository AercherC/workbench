# Phase 7B-R2：Evaluation Provenance 与 Timeout Attribution

Phase 7B-R2 只增强评测层的可追溯性，不改变 Agent Runtime、prompt、工具白名单、题本、
hidden tests、max steps 或 120 秒 wall timeout。

## 三层 identity

- `runtime_baseline_hash`：`src/kama_claude/core/**/*.py` 的内容 identity，表示 Agent Runtime。
- `evaluation_protocol_hash`：`evals/kama_eval/` 与 `evals/coding_capability_v1/` 中稳定 evaluator/harness
  Python 源码的内容 identity；排除 `cases*`、`tests`、缓存、结果和输出目录。
- `case_hash`：单个冻结 case 目录的题本与静态资产 identity，继续独立保留。

Git commit 和 dirty 状态仍写入 manifest，但不会替代内容 hash，也不会因为 dirty worktree
单独禁止运行。

## Resume 与 scoring

`run_manifest.json` 保存三层 identity、模型/provider、Python、tool profile、timeout policy、
diagnostics schema、budget 与每个 case 的版本/hash。resume 时 evaluator hash 不一致会显式
拒绝；同 hash 且 grader 已完成、`score_status=SCORED` 的 trial 可以复用；
`INFRA_ABORT` 或 `NOT_SCORED` trial 必须 fresh rerun。

## Timeout attribution

`attribution.json` 与 `attribution_summary.json` 是纯后处理产物，只读取
`result.json`、`execution_diagnostics.jsonl`、`worker_exit.json`，旧产物兼容读取
`partial_events.jsonl`。wall timeout 的 `last_active_phase`、`active_phases`、
`provider_waiting` 和 `tool_waiting` 只说明截止时观测到的活动层，不说明根因；除非存在明确
provider/tool/worker error 事实，`root_cause` 保持 `UNKNOWN`。

批次同时报告：

- `execution_completion_rate = SCORED / LAUNCHED`
- `capability_success_rate = FULL / SCORED`

两者不能合并为一个总 success rate。Phase 7B 仍保持 `NOT_CLOSED`，R2 的完成只表示 identity、
resume、执行可靠性分母和 timeout 证据链已具备。
