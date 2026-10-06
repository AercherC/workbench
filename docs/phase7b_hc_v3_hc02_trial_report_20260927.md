# Phase 7B HC-v3 HC02 单题试测报告

## 结果

- 真实 Agent 启动：1 次 HC02；HC08 启动：0 次。
- 状态：批次 `STOPPED`，trial 分类 `EVALUATION_LIMIT`，执行结果 `TOKEN_LIMIT`，`score_status=NOT_SCORED`。该 trial 不可评分，没有 FULL/FAIL 能力结论。
- 用量完整：是；模型响应：27；Agent 执行耗时 82.891 秒，批次总耗时 93.572 秒。

| token 项 | 实际用量 |
| --- | ---: |
| input | 19,258 |
| output | 11,796 |
| cache read | 370,432 |
| cache creation | 0 |
| **含缓存合计** | **401,486** |

单题 CLI 实际收到 `--max-tokens-including-cache 400000`。额度在每个响应完成后检查；第 27 个在途响应使累计用量超过 400,000，实际超出 1,486 tokens。400,000 是检查阈值，不是能中断在途响应的绝对硬上限。批次停止原因为 `UNSCORED_TRIAL`；没有重试或续跑。

## 行为证据

轨迹记录 26 步、30 次工具调用，其中 3 次失败；仅 1 次修改和 1 次验证。Agent 修改了 `click/types.py` 中默认参数类型推断逻辑，试图覆盖 list 与嵌套 tuple/list 默认值；但最后一次修改后未完成验证，目标、回归和 hidden 均无评分结果。轨迹还记录 19 次 same-action repeat（最多连续 16 次），没有记录状态违规或权限拒绝。该部分 patch 只能说明中断前的行为，不能作为功能成功证据。

停止原因是单题 token 额度触顶，并非 wall timeout。当前证据不足以判断 HC02 成败，也不支持立即启动 HC08；建议先由分析窗口审阅 patch 与轨迹，再决定是否另行调整额度或试测范围。

## 身份与产物

- v3 plan SHA256：`e0e46e131c39cfa048e8a39ca3892911c8c4f98fee10705d651c4f776e9708f1`
- v3 runner SHA256：`a0bd6c5f86faf94ebc7dc5e808a012a90ca71396a8a9f182e985fe9c8cc59336`；与 plan 内脚本自哈希及运行 manifest 一致。
- protocol v1/R5 freeze SHA256：`b51d5de32c4786334b08cb7eca0cd046e8671f9faca76718239ed6b1e0895d11`
- protocol v2 freeze SHA256：`3c6a0052137323bb1628df25e5c41b5b972f8fe495f6a315e8f4f4fcc0b4a2ad`
- v2 runner SHA256：`e867e7fbac007f5a3363d2c8a8e4bb49471e972a1f8ce40c99724c1c8bb48463`
- 离线检查：HC02 preflight 通过，5/5 oracle、baseline/regression、workspace/hidden 隔离和 NOP 检查均通过；针对性测试 29 项通过（v3 runner 8、v2 runner 15、model budget 6）。
- 结果目录：`eval_output/phase7b-r6-hc-v2-protocol-v3-HC02-20260927`；批次 manifest、HC02 result、trace、patch 和 attribution 均保留。
