# Phase 7B HC02 单题额度复盘与下一次试测规则

状态：仅离线复盘；没有新增真实 Agent trial。保留 HC-v3 的 `NOT_SCORED` 结果与全部冻结文件原样。

## 可核对事实

- HC-v3 只启动 HC02 一次，HC08 零次。HC02 在 27 个模型响应、82.891 秒后触发 `TOKEN_LIMIT`，最终 `EVALUATION_LIMIT / NOT_SCORED`，没有能力分数。
- 实际用量为 input 19,258、output 11,796、cache read 370,432、cache creation 0，含缓存合计 401,486；超过 400,000 检查阈值 1,486。缓存读取占合计约 92.27%。阈值在已完成响应之后检查，不能中断在途响应。
- 对 HC02 用旧 `tokens_per_success` 计算式（input + output）回算为 31,054；新含缓存总用量为 401,486，差额 370,432（缓存读取 370,432、缓存创建 0）。HC02 为 `NOT_SCORED`，该旧值是口径对照，不是成功 trial 的已报告聚合指标，也不代表能力或额度节省。
- 首次修改发生在第 26 个模型响应之后，当时累计 372,644 含缓存 tokens。此前有 29 次工具调用，其中 `bash` 16、`read_file` 8、`grep` 4、`list_dir` 1。第 27 个响应后触顶，因此修改后没有验证。
- 16 次 `bash` 主要用于查看本机安装的 Click 版本和源码，而非反复调用同一条命令；其中 3 次失败分别是两个不存在的 `.venv` Click 路径，以及一次导入不到 Click。`same_action_repeat_count=19` 的实现仅比较连续工具名，不能据此认定参数相同或动作无效。
- 将 trial 补丁中 `click/types.py` 的目标修改单独重现于临时 fixture，离线运行公开目标、回归、隐藏测试，结果为 3/3 通过。这是事后诊断，不改变正式 trial 的 `NOT_SCORED` 身份。原补丁还含 pytest 缓存文件，正式 grader 未运行，不能追认 `FULL`。

历史轨迹也存在先探查后修改，但 HC02 在额度触顶时明显偏晚。以下仅计 `edit`/`write_file` 首次调用之前的已完成模型响应；旧 R6 与 protocol-v2 的环境和题目不同，只用于定位行为，不合并能力成功率。

| trial | 首次修改前响应 / 全程响应 | 首次修改前含缓存 tokens / 全程 | 首次修改前 bash 调用 |
| --- | ---: | ---: | ---: |
| 旧 R6 HC04，FULL | 28 / 36 | 497,752 / 795,408 | 15 |
| 旧 R6 HC07，FULL | 13 / 17 | 106,271 / 165,310 | 7 |
| protocol-v2 HC01，FULL | 15 / 21 | 157,196 / 281,444 | 3 |
| protocol-v2 HC06，FULL | 6 / 9 | 31,531 / 60,270 | 0 |
| protocol-v2 HC10，FULL | 7 / 9 | 46,655 / 70,947 | 3 |
| protocol-v3 HC02，NOT_SCORED | 26 / 27 | 372,644 / 401,486 | 16 |

## 额度判断

40 万阈值是依据 protocol-v2 首轮 HC01/HC06/HC10 中最高的 281,444 tokens 设定，遗漏了同套题更早的有效试跑：旧 R6 的 HC04 为 795,408 tokens、36 个模型响应；R5 冻结清单记录的开发试跑最高为 664,231 tokens、33 个响应。因此 40 万适合作为低额度行为探针，不适合作为期望得到正式能力分数的通用上限。本次就在补丁写出后、验证之前触顶。

若下一次正式能力分数确实会改变 Phase 7B 决策，建议在**新批次计划**中使用：单题一次启动、39 个已完成响应、900,000 含缓存 tokens、题目冻结的 120 秒 wall timeout。900,000 比既有 1,200,000 阈值低 25%，比旧 R6 最高已评分用量 795,408 高约 13%；这是风险与可评分性的折中，不保证 trial 一定可评分，也不是绝对费用上限。在途响应仍可能越过 token 阈值。正式运行须先通过离线 preflight，并在 `NOT_SCORED`、用量不完整、达到任一上限或输出身份不符时停止，不重试、不自动启动第二题。

按 DeepSeek 官方说明，cache-hit 与 cache-miss 输入分开统计并按不同费率计费；本报告的“含缓存 token”是保守的评测用量指标，不能直接当作账单金额。若目标是货币成本，下一批还应记录运行时价格版本与实际账单口径；不应为此修改已经冻结的 HC-v3 结果。

## 下一步决策

1. 不复跑 HC02：其补丁已提供离线行为诊断，重复试跑主要是为了取得正式 D 类分数，成本收益目前不足。
2. 不立即运行 HC08：先把 HC-v3 的额度触顶记录为评测设计反馈，保持 Phase 7B `NOT_CLOSED`。
3. 若后续明确需要新增 E 类能力证据，优先准备 HC08 的单题新批次计划，按上述 900,000 token 与一次启动规则执行；不复用或改写 HC-v3 的冻结计划。若更需要正式 D 类分数，则把 HC02 作为单独的新批次，由该目标替代 HC08。
4. 已离线核对另五条历史轨迹，先探查后修改并非 HC02 独有；HC02 的探查占比更高，且在修改后未留下验证额度。后续若优化 Agent，先聚焦减少与当前工作区无关的外部包探查，并用冻结评测比较修改前后的可评分率与用量；不要根据 `same_action_repeat_count` 直接增加循环中断器或回改本次评测协议。

## 证据位置

- 原始批次：`eval_output/phase7b-r6-hc-v2-protocol-v3-HC02-20260927/budgeted_batch_manifest.json`
- 原始 trial：同目录下 `HC02/HC02/trial-1/result.json`、`patch.diff` 和 `runs/20260927-121648-f108fa/events.jsonl`
- 额度历史：`eval_output/phase7b-r6-hc-v2/budgeted_batch_manifest.json`、`eval_output/phase7b-r6-hc-v2-protocol-v2/budgeted_batch_manifest.json`、`evals/coding_capability_v1/hc_v2_test_protocol_v2_freeze_manifest.json`
- 重复动作指标实现：`evals/kama_eval/trajectory.py`
- DeepSeek 官方缓存说明：<https://api-docs.deepseek.com/guides/kv_cache/>；官方模型价格：<https://api-docs.deepseek.com/quick_start/pricing/>
