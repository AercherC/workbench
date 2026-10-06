# Phase 7B HC-v2-test protocol v3 初始批次准备记录

> 下文保留首次准备时的 HC02/HC08 双题方案和额度，作为历史记录；试测前已将正式 v3 plan 收窄为一次 HC02、400000 含缓存 token。当前结果与实际用量见 [HC02 单题试测报告](phase7b_hc_v3_hc02_trial_report_20260927.md)。

状态：已准备，未运行真实 Agent trial。Protocol v3 将批次题目选择与 v2 冻结 scorer 身份分开记录；原冻结清单、脚本及评测输出均保留。

## 题目与入口

- 选择 HC02（主能力 D：API/数据契约一致性）和 HC08（主能力 E：兼容行为变更），补充当前首轮 pilot 未直接采样的两类主能力。两题都为 medium，冻结 wall timeout 均为 120 秒。
- 批次固定顺序为 HC02、HC08，每题最多一个 trial，整批最多两次启动。scorer、runtime、完整 suite 和 case hash 均继承并复核 protocol v2，不按先前模型成败筛题。
- 批次计划：`evals/coding_capability_v1/hc_v2_test_protocol_v3_freeze_manifest.json`。

在仓库根目录执行：

```powershell
# 纯离线身份、baseline、oracle、hidden 与 workspace preflight；不运行 Agent/API。
.\.venv\Scripts\python.exe scripts\run_hc_v3_budgeted.py --preflight-only

# 后续正式两题试跑；本次未执行。
.\.venv\Scripts\python.exe scripts\run_hc_v3_budgeted.py

# 仅从同一 v3 批次续跑已评分且 usage 完整的 case，输出目录必须是新的空目录。
.\.venv\Scripts\python.exe scripts\run_hc_v3_budgeted.py `
  --output eval_output/phase7b-r6-hc-v2-protocol-v3-HC02-HC08-20260927-resume-1 `
  --resume-from eval_output/phase7b-r6-hc-v2-protocol-v3-HC02-HC08-20260927
```

## Token 风险与停止条件

- 名义批次上限为 **2,400,000 tokens**，按 input、output、cache read、cache creation 四项相加；每题上限为 **1,200,000 tokens**，最多 **39 个已完成模型响应**。
- 单题响应数及 token 上限在每个响应完成后、下一次请求前检查；批次 token 上限在每题结束后检查。已在途响应不能由该 guard 中断，可能越过单题或批次上限；它的实际用量会写入报告，之后停止。差额由最后一个在途响应决定，当前 guard 没有对该响应设置可据以报告的严格数值上界。
- 任一 trial 未评分、token usage 缺失/不完整、输出缺失或启动状态不明时立即停止；未评分或状态不明的 trial 不重试。达到两次启动或累计 token 上限后不再启动下一题。
- 正式运行前要求离线 preflight 全部通过、冻结身份与模型配置匹配，并为首次运行选择未使用的输出目录。正式运行中遇到未评分结果、额度触顶或 usage 不完整即停止，不扩题、不补跑该 trial。

## 已验证

- HC02、HC08 preflight 均通过：baseline target 失败、regression 通过、oracle 各 5/5、NOP 被拒绝，workspace 与 hidden 均隔离。
- `tests/unit/test_hc_v3_budgeted_runner.py`：6 passed；既有 `tests/unit/test_hc_v2_budgeted_runner.py` 与 `evals/coding_capability_v1/tests/test_model_budget.py`：21 passed；新文件 Ruff 检查通过。
- v1/R5 freeze SHA256 保持 `b51d5de32c4786334b08cb7eca0cd046e8671f9faca76718239ed6b1e0895d11`；protocol v2 freeze 保持 `3c6a0052137323bb1628df25e5c41b5b972f8fe495f6a315e8f4f4fcc0b4a2ad`；v2 runner 保持 `e867e7fbac007f5a3363d2c8a8e4bb49471e972a1f8ce40c99724c1c8bb48463`。既有 v2 结果仍为 HC01/HC06/HC10 三题 3/3 SCORED/FULL、412,661 tokens；v3 默认输出目录目前不存在。
- 工作树在任务开始前已有大量未提交修改及历史评测产物。本次只新增 v3 runner、v3 plan、对应离线测试和本报告，没有改写 v1/v2 冻结、v2 runner 或旧结果。

## 未验证

HC02/HC08 的真实模型耗时、token 实际消耗和评分结果尚未产生；本窗口没有启动 Agent trial，也没有调用真实模型/API，未消耗模型额度。
