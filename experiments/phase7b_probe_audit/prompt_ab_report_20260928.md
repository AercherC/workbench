# Phase 7B HC02 prompt A/B 试跑报告

## 结论

本轮未形成可比较的 A/B 结果。只启动了 default 基线臂；它在 HC02 的 120 秒墙钟上限触发 `TRIAL_WALL_TIMEOUT`，以 `INFRA_ABORT / NOT_SCORED` 结束。第 34 步仍有 provider 请求在途，记录的用量不完整，因此按预登记停止规则，没有启动 variant，也没有重试。

这不是能力失败或成功的评分结果，也不是响应数或 token 资源上限结果。当前没有有效分数、A/B 差值或对 variant 的结论。

## 锁定身份与运行边界

| 项目 | 本轮值 |
|---|---|
| 案例 | HC02 v2，案例 SHA-256 `c67ca30de8469b3812b5573d845dffbbce36a5a7f573c5b8b2c5cafd89ed2dd5` |
| 模型 / provider | `deepseek-flash` / `anthropic` |
| 工具配置 | `coding-no-subagent`，HC02 原有白名单 |
| 每臂上限 | 39 个 provider 响应、含缓存 900,000 tokens、120 秒 |
| 总预算 | 两臂最多 1,800,000 tokens；本轮仅启动一臂 |
| 代码快照 | commit `a8528753e2d57869a4716c73bb8c2c3d1158bd28`；运行清单记录 `git_dirty: true` |
| Agent Runtime 哈希 | `6a4b8f600ddcb1af3b976716fd38298a246f077350eb55ba97b73263a334112a`，与原 HC02 freeze 相同 |
| 当前 evaluator protocol 哈希 | `7de0dfb8aa54675850908269f01865c5a9a49f3624876200bedd955d8904e99` |

当前 protocol 哈希与既有 freeze 记录的 `2c6f3583a2f4e40d49b3cc62695fce50dece72483f7371c7ca293cbef811a408` 不同；本轮清单保留了这个差异，没有将其描述为协议未变。案例、模型、provider、grader 和 Runtime 均按计划锁定。本轮不与历史 HC02 单次运行做定量比较。

计划中的 prompt 身份为：default effective prompt SHA-256 `f8d6d354cb4bbb8cd61efa600e61a709993d4bf141046e06c2b5be396db27587`；variant effective prompt SHA-256 `d502b174265019144f6f54df0da596983b65ca3c2a8e074b8b12ef79a091fd65`，附加段 SHA-256 `5da57fd04bbb57a3bbfb904fbe434785b39f3e5247183612f77d791e85b40254`。variant 的哈希是预登记值，该臂没有实际执行。

## 运行前检查

- 离线准备已通过 `validate_case(oracle_runs=5)`。
- 六条旧轨迹审计完成，六条交叉核对均通过；没有重新标注旧轨迹。
- 离线 wiring 检查通过，分别验证 default 与 variant 的四请求 prompt 路径、permission deny 之后后续工具行为，以及跨进程等待授权恢复；该检查没有调用真实 API。
- 既有 `tests/integration/test_runtime_recovery_e2e.py` 结果为 `4 passed`。
- 先写入实验计划与 identity，再执行唯一一次真实试跑。provider credential 只核验了存在性，没有读取或写出密钥。

## default 基线原始结果

| 指标 | 原始记录 |
|---|---:|
| 状态 | `INFRA_ABORT`，`TRIAL_WALL_TIMEOUT`，`NOT_SCORED` |
| 墙钟时间 | 120.266 秒 |
| 已结束步骤 | 33；第 34 步的 provider 请求仍在途 |
| 已记录 provider 响应数 | 33 |
| input / output tokens | 105,325 / 10,972 |
| cache read / cache creation tokens | 442,752 / 0 |
| 已回报 token 小计 | 559,049，**用量不完整** |
| provider 请求状态 | `pending_provider_response: true`，`token_usage_complete: false` |
| 完成事件 | 未见 `run.finished`；没有 final answer |
| patch | `patch.diff` 为空；没有可评分补丁 |

已回报 token 小计是超时前的部分观测值，不是最终总用量；在途响应可能尚未计入。虽然目前观测到的响应数与 token 小计均低于配置上限，但不能据此把本次归类为 `MODEL_CALL_LIMIT` 或 `TOKEN_LIMIT`。

## 工具轨迹与停止原因

部分事件流记录了 38 组 `tool.call_started` / `tool.call_finished`：`bash` 23 次、`read_file` 10 次、`grep` 3 次、`list_dir` 1 次、`edit` 1 次；记录到的 bash 退出码均为 0。事件只保留工具名、部分 bash 分类/指纹及退出码，不含完整命令参数、工具输入输出或模型回复。因此这里不依据调用次数推断探查目的、测试覆盖或代码语义；现有证据只能确认事件计数、退出状态、空 patch，以及最终在 provider 请求中超时。

预登记规则只允许在首臂以资源上限 `NOT_SCORED` **且 identity 与用量完整**时继续第二臂。本次是墙钟超时的 infra abort，并且 provider 请求在途导致用量不完整；runner 将实验标为 `STOPPED`，原因 `POST_TRIAL_VALIDATION_FAILED`，`launched_trial_count` 为 1。variant 未启动是该停止规则的执行结果。

## 结果解释

本轮只能说明 default 臂在当前 120 秒上限内没有完成，无法得出 HC02 能力分数，也无法回答附加 prompt 是否改善了能力、工具使用或成本。应将它作为一次被截断的基础设施运行保留；不应将 `summary.json` 中的 `0.0` 成功率解读为 capability score。当前 A/B 结论为 **不完整 / 不可比较**。

## 产物索引

- 预登记计划：`experiments/phase7b_probe_audit/prompt_ab_plan_20260928.json`
- 离线预检：`experiments/phase7b_probe_audit/prompt_ab_preflight_20260928.json`
- 实验总清单：`eval_output/phase7b-probe-ab-hc02-20260928/experiment_run_manifest.json`
- 机器可读比较状态：`eval_output/phase7b-probe-ab-hc02-20260928/comparison.json`
- default 原始试跑目录：`eval_output/phase7b-probe-ab-hc02-20260928/default/HC02/trial-1/`
- 完整执行诊断：`eval_output/phase7b-probe-ab-hc02-20260928/default/HC02/trial-1/execution_diagnostics.jsonl`
- 截断事件流：`eval_output/phase7b-probe-ab-hc02-20260928/default/HC02/trial-1/partial_events.jsonl`
