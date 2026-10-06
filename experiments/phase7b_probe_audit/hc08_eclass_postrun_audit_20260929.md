# HC08 E-class trial 补充审计

此文件只读核对已完成的 trial 产物，不修改预注册计划、原始清单或 trial，也不触发模型请求。

## 原始运行状态

- 预注册身份：`phase7b-hc08-eclass-isolated-20260929`。
- 原 runner 清单状态：`EVIDENCE_MISMATCH`；未重试。
- `run_trial` 的标准 grader 结果：`FULL / SCORED`；target、regression、hidden 和 workspace 检查均通过。
- 实际耗时 22.43 秒，9 steps、12 次工具调用、0 次 tool timeout。
- 用量完整：9 个 provider responses，64,244 含缓存 tokens；原始事件与安全诊断逐项一致。
- 首次 edit 前：6 个 responses、34,357 含缓存 tokens。

## 提示证据审计

9/9 请求的预登记默认提示哈希匹配，默认提示均存在，variant appendix 出现次数均为 0；诊断未保存提示正文。9/9 请求的实际 system hash 都不等于默认提示底稿 hash。原 runner 把这项相等作为硬条件，因此将 trial 标记为 `EVIDENCE_MISMATCH`。可用证据不能还原实际 system hash 差异的来源。

逐请求证据足以确认登记的默认提示存在且 HC02 variant appendix 未出现；但原预注册 runner 的审计身份已判定不匹配。本补充审计不把 grader 的 `FULL / SCORED` 提升为通过预注册身份校验的能力结果，也不把这次 trial 当作有效 E-class 成绩。

## 安全探查摘要

- 明确外部源码探查：0。
- workspace 探查：7。
- 来源不明：0。

## 产物

- 预注册计划：`experiments/phase7b_probe_audit/hc08_eclass_plan_isolated_20260929.json`
- 原 runner 报告：`experiments/phase7b_probe_audit/hc08_eclass_report_isolated_20260929.md`
- 原机器清单：`eval_output/phase7b-hc08-eclass-isolated-20260929/experiment_run_manifest.json`
