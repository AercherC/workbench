# Phase 7B HC02 工作区优先提示：隔离修复后两对 A/B

- 实验身份：`phase7b-hc02-prompt-ab-isolated-20260929`；状态：`COMPLETE`。
- 预注册指纹：`d40567a6340178a9b50785a095079f9a8aa0eabca7e17ec97712d759a45a0727`。
- 旧 repeat2 污染批次不纳入任何效果估计。
- 每臂预算：50 steps、360 秒、45 个响应、900,000 含缓存 token；最多四次真实 trial。
- 配置：deepseek-flash / anthropic；temperature、top_p 不发送，单响应 max_tokens=8192。

## Trial 结果

| Pair / arm | 评分 | 正确性 (target/regression/hidden) | 含缓存 token | 响应 | 首改前 token / 响应 | Tool timeout | 外部源码 / 本地 / unknown | Wall 秒 | 提示请求 |
|---|---|---|---:|---:|---:|---:|---|---:|---|
| 1 / default | NOT_SCORED/EVALUATION_LIMIT | None/None/None | 947323 | 38 | 427124 / 25 | 0 | 2 / 35 / 0 | 186.34 | PASS 38 |
| 1 / variant | SCORED/FULL | True/True/True | 457378 | 30 | 351213 / 26 | 0 | 8 / 16 / 1 | 85.17 | PASS 30 |
| 2 / variant | SCORED/FULL | True/True/True | 755291 | 38 | 388037 / 26 | 0 | 2 / 21 / 2 | 114.45 | PASS 38 |
| 2 / default | NOT_SCORED/EVALUATION_LIMIT | None/None/None | 924508 | 40 | None / None | 0 | 2 / 24 / 4 | 124.08 | PASS 40 |

## FULL 配对比较

没有可用于提示效果估计的完整 FULL 配对；NOT_SCORED 配对不作比较。

## 旧 Pair 2 default 超时核验

安全诊断能确认两次 bash 工具调用以 python 类别结束为 TOOL_TIMEOUT，约 60.266 秒和 120.015 秒；原命令正文未保留，不能从指纹还原原因。
旧 external_probe_count 把 workspace 内读取与 Git 检查误算为 external。本次使用 external_source_probe_count，只有成功的明确网络取源或 workspace 外 site-packages 源码读取才计 external；不能确认的标 unknown。

## 提示隔离与结论边界

零 API worker 捕获确认 default 实际 system 不含 variant，variant 每次仅含一次；控制文件、SessionStore/checkpoint 与离线捕获位于 Agent workspace 外。诊断保存每请求 system 哈希和 appendix 出现次数，不保存提示正文。
只有同时达到 SCORED/FULL 且 token usage 完整的配对用于提示比较；本结果不把 HC08 或旧污染 batch 纳入节流结论。

## 产物

- 预注册计划：`experiments/phase7b_probe_audit/prompt_ab_plan_isolated_20260929.json`
- 机器清单：`eval_output/phase7b-hc02-prompt-ab-isolated-20260929/experiment_run_manifest.json`
- 配对比较：`eval_output/phase7b-hc02-prompt-ab-isolated-20260929/comparison.json`
- 离线隔离验收：`experiments/phase7b_probe_audit/offline_isolation_result_20260929.json`
