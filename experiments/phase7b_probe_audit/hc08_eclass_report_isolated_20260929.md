# Phase 7B HC08 E-class 独立 trial

- 实验身份：`phase7b-hc08-eclass-isolated-20260929`；状态：`EVIDENCE_MISMATCH`。
- 预注册指纹：`a15d1f2713c9646c8eb59bd3786dc35bc08412ccbd0f2128c20f71277f591775`。
- 单次 frozen HC08 trial，默认系统提示；不与 HC02 或其他 HC08 结果配对。

## 结果

| 评分 | 正确性 (target/regression/hidden) | 含缓存 token | 响应 | 首改前 token / 响应 | Tool timeout | 外部源码 / 本地 / unknown | Wall 秒 | 提示请求 |
|---|---|---:|---:|---:|---:|---|---:|---:|
| None/None | None/None/None | None | None | None / None | None | unknown / unknown / unknown | None | None |

## 证据边界

逐请求提示哈希通过且 appendix 出现次数为 0 时，确认本次使用冻结默认提示；报告不保存提示正文。
一个 HC08 trial 只支持个案描述，不支持 E-class 总体能力或提示效果推断。
含缓存 token 在每个完整 provider response 后检查；最后一个在途响应可能跨过单臂上限。

## 产物

- 预注册计划：`experiments/phase7b_probe_audit/hc08_eclass_plan_isolated_20260929.json`
- 机器清单：`eval_output/phase7b-hc08-eclass-isolated-20260929/experiment_run_manifest.json`
