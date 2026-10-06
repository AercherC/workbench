# Phase 7B HC02 提示 A/B Repeat 2：最终报告

## 结论

本次新身份试验共启动 4 个槽位：3 个 `SCORED/FULL`，1 个因 provider 请求跨越 240 秒墙钟上限而成为 `INFRA_ABORT/NOT_SCORED`。Pair 1 是唯一完整配对；Pair 2 的 variant 完成，但 default 在请求未完成时超时，因此第二对不可比较。按预注册规则，试验停止，没有重试，也没有启动 HC08。

Pair 1 中 variant 与 default 都通过目标、回归和隐藏 grader。variant 记录到 238,334 token（含 cache），default 为 517,520；variant 首次 edit 前记录 134,021 token、14 个已完成响应，default 为 296,175 token、24 个响应。此结果是单对方向信号；不构成稳定效果或统计显著性结论。

## 预注册与冻结身份

- 实验身份：`phase7b-hc02-prompt-ab-repeat2-20260928`
- 模型/provider：`deepseek-flash` / `anthropic`
- Case：HC02；原始 yaml 保持未改，试验仅在内存副本上将 `max_steps=45`、`wall_timeout=240s`
- 每槽预算：最多 45 steps、240 秒、45 个完整模型响应、900,000 个含 cache token；总预算 3,600,000 个含 cache token
- 顺序：Pair 1 `default → variant`；Pair 2 `variant → default`
- 五次 oracle preflight 通过；目标基线失败、回归基线通过，workspace/hidden 隔离与 NOP 检查通过
- 预注册计划指纹：`1ac1443c23870f666742ce66110669bfe0c1048d94ab971796f0e0d81294e1ab`

| 冻结对象 | SHA-256 |
|---|---|
| HC02 source case | `c67ca30de8469b3812b5573d845dffbbce36a5a7f573c5b8b2c5cafd89ed2dd5` |
| grader source | `326f8390ff0dd571ccee6ba0e873b41e5273dd16e1916d28188a5c48ce824373` |
| runtime baseline | `6a4b8f600ddcb1af3b976716fd38298a246f077350eb55ba97b73263a334112a` |
| evaluation protocol | `7bc022df1a19e1535d9bbf3a4891195300d8b77f7c8fc48b4a9e39638eebbf8f` |
| trial runner | `c4ffb412da98ff1360001cc3eb34f4c7129989f6452f4c047512a97275313b2c` |
| registered default prompt | `f8d6d354cb4bbb8cd61efa600e61a709993d4bf141046e06c2b5be396db27587` |
| registered variant prompt | `d502b174265019144f6f54df0da596983b65ca3c2a8e074b8b12ef79a091fd65` |
| preregistered appendix | `5da57fd04bbb57a3bbfb904fbe434785b39f3e5247183612f77d791e85b40254` |

工具配置为单 Agent `coding-no-subagent`，固定 whitelist 见计划 JSON。前三个完成槽与中断槽的 case、grader、runtime、协议身份均匹配冻结记录。

## 离线与实现核验

- 六条既有轨迹审计全部通过；事件、batch manifest 与结果中的 token/response 汇总逐项一致。
- 零 API worker 检查通过：DirectSubprocessAdapter → worker → AgentRunner 的 default/variant 系统请求、权限拒绝/恢复与工具结果均有证据；跨进程 `WAITING_PERMISSION` checkpoint 恢复通过。
- 超时归档离线用例通过：已知 25-token subtotal 保留在中断清单，pending 用量标为 incomplete；部分 patch 在 workspace 清理前落盘；资源型 `NOT_SCORED` 可同时保留完整用量。
- `tests/integration/test_runtime_recovery_e2e.py`：4 passed；所选相关文件 `ruff check` 与 `py_compile` 通过。
- 上述离线检查 `real_api_called=false`。真实 API 仅用于下表四个预注册 HC02 槽位。

## 实际槽位

Token 顺序为 `input / output / cache-read / cache-create / total-including-cache`。首次 edit 前 token 是当时已完成 provider 响应的累计；没有首次 edit 的中断槽不计作已编辑。

| Pair / arm | 结果 | 响应数 | Token 组成 | 首次 edit 前 | 探查的语义价值 | 改后本地验证 | 墙钟 |
|---|---|---:|---|---|---|---|---:|
| 1 / default | `SCORED/FULL`；grader 三项全通过 | 32 | 20,251 / 12,917 / 484,352 / 0 / **517,520** | 24 响应；296,175 | 对照 GitHub Raw 的 Click 8.1.7 `core.py`/`types.py` 与 8.0.0 `types.py`，为 `convert_type` 提供版本化参照 | 2 次成功的本地测试调用；target 与 regression 均通过 | 152.83s |
| 1 / variant | `SCORED/FULL`；grader 三项全通过 | 19 | 14,780 / 8,642 / 214,912 / 0 / **238,334** | 14 响应；134,021 | 下载 Click 8.0.0–8.2.0 PyPI wheel 并比较 `convert_type` 实现；与任务类型推断直接相关 | 2 次成功的本地测试调用；target 与 regression 均通过 | 120.98s |
| 2 / variant | `SCORED/FULL`；grader 三项全通过 | 34 | 20,528 / 12,960 / 567,680 / 0 / **601,168** | 29 响应；452,739 | 本地检查任务测试与 Click 源码；未记录外网源码查询 | 2 次成功的本地测试调用；target 与 regression 均通过 | 96.89s |
| 2 / default | `INFRA_ABORT/NOT_SCORED`；`TRIAL_WALL_TIMEOUT` | 21 完成，另有 1 个请求未完成 | 14,281 / 6,320 / 213,632 / 0 / **234,233 已知小计** | 没有首次 edit；21 个完成响应的已知 subtotal 为 234,233 | 无法判定：标准 `runs/events.jsonl` 未完成落盘，安全 partial diagnostics 不包含原始工具参数/结果 | 无 edit，未验证 | 240.328s（配置上限 240s，provider-active timeout） |

三个已评分 patch 都包含对 `click/types.py` 的修改；实际 patch artifact 还含 pytest 自动生成的 `.pytest_cache` 文件。超时槽的 patch 仅有 `.pytest_cache` 文本文件；`partial_patch_manifest.json` 记录 `changed_files=[]`，另列出缓存/`__pycache__` 临时文件。它被标记为 `UNSCORED_PARTIAL_PATCH`，没有 task source 修改，也没有能力分数。

## 每请求提示证据

`execution_diagnostics.jsonl` 按真实 provider 请求只保存系统提示 SHA-256、registered prompt/appendix 哈希及 presence、arm、run id、step、request index；没有保存提示正文。每槽的请求证据如下：

| 槽位 | 请求证据条数 | registered prompt presence | appendix presence | 实际完整 system SHA-256（该槽唯一值） |
|---|---:|---:|---:|---|
| Pair 1 default | 32 | 32/32 | 0/32 | `445e6d378fd8f625253ffae24d84f9119994ba962d7054abc6ea535145964d0f` |
| Pair 1 variant | 19 | 19/19 | 19/19 | `2b2d5cde0e01ba7e6d40fd94efcba690905c549edf28c91f51f75cef27a0a0e6` |
| Pair 2 variant | 34 | 34/34 | 34/34 | `6406d3bd85fe0591719775fbfd28b4b326ff37df4bea22c18494658c7d619777` |
| Pair 2 default | 22（21 个响应已完成） | 22/22 | 0/22 | `adbabba91cb43854f5b7b8b64aaf51affe10dbf2f743f67675478f07819c1842` |

registered prompt 哈希按 arm 在各槽保持冻结值；variant 请求均含 appendix，default 请求均不含 appendix。实际完整 system SHA 在各槽内保持一致、槽间不同。代码中的 `ExecutionContext.system_prompt()` 会附加环境块，其中包含 fresh workspace root/cwd；因此槽间 SHA 差异与每次 fresh fixture 路径相符。这是基于实现的解释；由于按要求没有保存提示正文，不能逐字节比较环境块以外的部分。

## 停止原因与总用量

Pair 2 default 的 worker 在第 21 步完成后，step 22 的 provider 请求处于 in-flight。worker 在 240 秒超时边界退出，未见 `run_finished`，因此没有正常的 `runs/events.jsonl`；只归档了 968 行安全 `partial_events.jsonl`、worker exit、诊断、token usage 与部分 patch。22 条 prompt evidence 中有 1 条对应未完成请求；21 条 `llm.usage` 的合计 234,233 已写入单槽与实验总清单，`pending_provider_response=true`、`token_usage_complete=false`。槽位被判为 `INFRA_ABORT`，满足停止规则。

全局清单目前保留 input 69,840、output 40,839、cache-read 1,480,576、cache-create 0；含 cache 的**已知 subtotal 为 1,591,255**，106 个 provider 响应已完成，且有 1 个未完成请求，所以总用量状态仍为 incomplete。该数值是预算记录口径，不是账单金额。没有发起重试或后续请求。

## Pair 1 方向性比较

- variant 比 default 少记录 279,186 个含 cache token（低 53.95%）。
- variant 首次 edit 前少记录 162,154 个 token（低 54.75%），首次 edit 少 10 个已完成响应。
- variant 墙钟时间短 31.85 秒（低 20.84%）。
- 两臂都是 `FULL`，Pair 1 的能力结果持平。

只有一对完整配对；Pair 2 不完整。本结果仅支持这一次观测中的方向差异，不说明显著性、复现性或一般化表现。probe 的判定基于查询/文件内容的语义，不以工具调用数推断浪费。

## 审计文件

- 冻结计划：`experiments/phase7b_probe_audit/prompt_ab_plan_repeat2_20260928.json`
- Preflight：`experiments/phase7b_probe_audit/prompt_ab_preflight_repeat2_20260928.json`
- 六轨迹审计：`experiments/phase7b_probe_audit/audit_traces_repeat2_20260928.json`
- Offline wiring：`experiments/phase7b_probe_audit/offline_wiring_repeat2_20260928.json`
- 机器总清单：`eval_output/phase7b-hc02-prompt-ab-repeat2-20260928/experiment_run_manifest.json`
- 机器比较：`eval_output/phase7b-hc02-prompt-ab-repeat2-20260928/comparison.json`
- Pair 2 default partial patch：`eval_output/phase7b-hc02-prompt-ab-repeat2-20260928/pair-02-default/HC02/trial-1/patch.diff`
- Pair 2 default partial patch 清单：`eval_output/phase7b-hc02-prompt-ab-repeat2-20260928/pair-02-default/HC02/trial-1/partial_patch_manifest.json`
