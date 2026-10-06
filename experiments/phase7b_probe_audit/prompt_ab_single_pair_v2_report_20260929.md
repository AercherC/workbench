# Phase 7B HC02 工作区优先提示：单组隔离 A/B

- 实验身份：`phase7b-hc02-prompt-ab-single-pair-v2-20260929`；状态：`COMPLETE`。
- 预注册指纹：`92dfd078b5ffa7b90b23f798c705181c2abf1543ff4cf7074a857a93dc39e42a`。
- 顺序：default → variant；每臂最多启动一次；不进行重试或第二组配对。
- 单组结果只作探索性个案描述，不作统计显著性或稳定节流结论。
- 单臂额度：55 steps、480 秒、55 个响应、1,440,000 含缓存 tokens；总额度 3,000,000 含缓存 tokens。
- 预算余量依据：历史最大单响应 53,022 tokens；本次按每臂 60,000 tokens 预留。
- 含缓存 tokens 是评测额度单位，不表示美元成本；上下文占用率单独使用 context_pct。

## Trial 结果

| 配对 / arm | 评分 | target/regression/hidden | 含缓存 tokens | 响应 | 首改前 tokens / 响应 | timeout | wall 秒 |
|---|---|---|---:|---:|---|---:|---:|
| 1 / default | SCORED/FULL | True/True/True | 859737 | 35 | 503001 / 26 | 0 | 159.89 |
| 1 / variant | SCORED/FULL | True/True/True | 880736 | 36 | None / None | 0 | 153.83 |

## 配对比较

差值按 variant − default 计算。单组结果只作探索性个案描述。

- 含缓存评测 tokens：20999。
- Provider 响应数：1。
- 首改前 tokens / responses：None / None。
- Wall time：-6.059999999999974 秒。

## 证据边界

token 上限在每个完整 Provider response 后检查；最后一个在途响应可能使单臂用量跨过上限。
实际 system hash 可包含运行时动态环境说明；登记提示 hash、提示在场和 appendix 出现次数分别审计。

## 产物

- 计划：`experiments/phase7b_probe_audit/prompt_ab_single_pair_v2_plan_20260929.json`
- 清单：`eval_output/phase7b-hc02-prompt-ab-single-pair-v2-20260929/experiment_run_manifest.json`
- 比较：`eval_output/phase7b-hc02-prompt-ab-single-pair-v2-20260929/comparison.json`
