# Phase 7B Agent 试测 token 额度离线审计

审计日期：2026-09-27。脚本逐个读取本地 batch manifest，只统计 `trial_launched=true` 的记录。
用量完整要求 `token_usage_complete=true`、四项 token 分量与总量齐全，且
`input_tokens + output_tokens + cache_read_tokens + cache_creation_tokens` 与
`total_tokens_including_cache` 一致；口径与 `TrialUsage.total_tokens` 相同。

若任一已启动 trial 用量不完整，完整记录的小计只作为全批次已知下界，全批次总量与
`tokens_per_FULL` 均标为未知。该下界不把不完整 trial 的缺失用量补成零。只有每条用量完整且
FULL 数大于零时，才用整批所有 trial 的总 token 除以 FULL 数；失败或未评分 trial 的支出也在分子中。
没有 FULL 的批次显示 N/A。

## 批次结果

| 批次（各自独立） | 已启动 | SCORED/FULL | SCORED 非 FULL | NOT_SCORED | 用量不完整 | 完整用量小计 / 全批次已知下界 | 全批次总量 | tokens_per_FULL |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `phase7b-r6-hc-v2` | 3 | 2 | 0 | 1 | 1（HC11） | 960,718 | 未知 | 未知 |
| `phase7b-r6-hc-v2-protocol-v2` | 3 | 3 | 0 | 0 | 0 | 412,661 | 412,661 | 137,553.67 |
| `phase7b-r6-hc-v2-protocol-v3-HC02-20260927` | 1 | 0 | 0 | 1 | 0 | 401,486 | 401,486 | N/A（无 FULL） |

### 按结果分组的小计

- **R6 HC-v2**：`SCORED/FULL` 两条完整记录共 960,718（HC04 795,408；HC07 165,310）。
  `NOT_SCORED` 的 HC11 用量不完整，因此该组小计未知；manifest 中该 trial 的四项为零并不代表
  实际用量为零。该批次总量未知，不能计算 tokens_per_FULL。
- **protocol-v2**：三条 `SCORED/FULL` 完整记录共 412,661（HC01 281,444；HC06 60,270；
  HC10 70,947）。全批次 tokens_per_FULL 纳入三条 trial 的全部用量。
- **protocol-v3 HC02**：HC02 为 `NOT_SCORED / EVALUATION_LIMIT`，完整记录了 401,486 token。
  这是已发生的 token 使用，但不是成功指标；批次没有 FULL，因此 tokens_per_FULL 为 N/A。

不同 protocol 的批次没有合并成一个成功率或作跨协议分数比较。本审计不推断货币账单，也不推断
Agent 能力变化。

## 设计佐证

SWE-agent 将逐实例 trajectory 文件与批次的 exit-status 文件分别保存，支持把执行记录与最终评测结果
分开看。[SWE-agent trajectories / output files](https://swe-agent.com/latest/usage/trajectories/)
mini-SWE-agent 提供全局模型调用次数和美元成本限制，说明试测可以将资源预算作为运行时约束管理。
[mini-SWE-agent global configuration](https://mini-swe-agent.com/latest/advanced/global_configuration/)
OpenAI Agents API 文档指出 usage 可能未知，缺少 usage 不代表零；缓存输入仍按缓存输入价格计费。
[OpenAI Agents API observability and usage](https://developers.openai.com/api/docs/guides/agents-api/observability)
这些资料仅用于说明审计设计，不用于比较其评测分数与本项目结果。

## 下一步最小行为建议

已有轨迹核查表明，HC02 先检查了工作区源码和测试、复现本地失败，随后才比对安装版 Click；
已评分的 HC04 也进行过较长的外部版本比对。因此不能把外部探查直接视为无效消耗，
“工作区优先”提示本身也未针对 HC02 的实际分叉点。下一步只需离线标注：本地失败复现后，
外部比对要回答什么未解决疑点、得到答案后何时返回本地修改和验证，再决定是否提出行为改动。
不要仅通过调低 HC02 的 40 万 token 上限复测：上次在该上限触发时刚写出补丁、尚未验证，
继续收紧更可能得到 `NOT_SCORED`，不能证明 Agent 的单题效率提高。真实对照试测须另行冻结
相同题目、模型、预算和评分口径；本审计不代表已节省额度。

复现命令：

```powershell
python scripts/phase7b_token_usage_audit.py `
  eval_output/phase7b-r6-hc-v2/budgeted_batch_manifest.json `
  eval_output/phase7b-r6-hc-v2-protocol-v2/budgeted_batch_manifest.json `
  eval_output/phase7b-r6-hc-v2-protocol-v3-HC02-20260927/budgeted_batch_manifest.json
```
