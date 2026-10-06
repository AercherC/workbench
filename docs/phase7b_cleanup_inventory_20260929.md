# Phase 7B 清理与证据保留清单（2026-09-29）

## 处置结论

本轮没有删除或合并已有实验文件。检查到的同内容审计 JSON 都被独立预注册计划按路径引用；旧 runner、计划、清单和结果也共同构成冻结实验身份或后续审计输入。直接删文件或改写旧产物会破坏可复核性。

## 重复审计文件

| 文件 | SHA-256 | 已确认的引用方 | 处置 |
|---|---|---|---|
| `experiments/phase7b_probe_audit/audit_traces_result_20260928.json` | `77d3c74c26cf78c15f9b78639f6ea6e64cd5bb7e82e1f7b13c76394667e7d570` | `prompt_ab_plan_20260928.json` 的 `audit_traces_path`；`run_prompt_ab.py` 的 `AUDIT_PATH` | 保留 |
| `experiments/phase7b_probe_audit/audit_traces_repeat2_20260928.json` | `77d3c74c26cf78c15f9b78639f6ea6e64cd5bb7e82e1f7b13c76394667e7d570` | `prompt_ab_plan_repeat2_20260928.json` 的 `six_trace_audit_path`；`run_prompt_ab_repeat2.py` 的 `AUDIT_PATH` | 保留 |

两文件字节相同，但它们属于不同计划和实验身份，不能仅按内容哈希合并。以后若要统一存储，应先设计保留原路径身份的兼容层，并单独生成新计划；本轮不改历史记录。

## 冻结实验与结果

| 实验资料 | 关联关系 | 处置 |
|---|---|---|
| `run_prompt_ab.py`、`prompt_ab_plan_20260928.json`、`prompt_ab_report_20260928.md` | HC02 首轮计划绑定对应 runner 和 trace 审计；结果报告描述该轮运行 | 保留原件 |
| `run_prompt_ab_repeat2.py`、`prompt_ab_plan_repeat2_20260928.json`、`prompt_ab_report_repeat2_20260928.md` | repeat2 计划绑定独立 runner 与 repeat2 审计 JSON | 保留原件 |
| `run_prompt_ab_isolated.py`、`prompt_ab_plan_isolated_20260929.json`、`prompt_ab_report_isolated_20260929.md` 与 `eval_output/phase7b-hc02-prompt-ab-isolated-20260929/` | 既有 HC02 隔离运行及其四个槽位、清单和比较产物 | 保留原件；不并入新的一对结果 |
| `run_hc08_eclass_isolated.py`、`hc08_eclass_plan_isolated_20260929.json`、`hc08_eclass_report_isolated_20260929.md` 与 `eval_output/phase7b-hc08-eclass-isolated-20260929/` | HC08 计划还引用旧 HC02 清单作为输入；原始状态为 `EVIDENCE_MISMATCH` | 保留原始状态和证据 |
| `hc08_eclass_postrun_audit_v2_20260929.json`、`hc08_eclass_postrun_audit_v2_20260929.md`、`audit_hc08_eclass_evidence_v2.py` | 新的只读复核；补充动态 system hash、登记提示在场和 appendix 次数的独立检查 | 作为新版本并列保存，不覆盖旧报告 |

新的一对实验使用独立的 `run_prompt_ab_single_pair_v2_20260929.py`、预注册计划和输出目录。其计划指纹为 `92dfd078b5ffa7b90b23f798c705181c2abf1543ff4cf7074a857a93dc39e42a`；两臂均为 `SCORED/FULL`，目标、回归、隐藏用例和工作区校验均通过。含缓存评测 tokens 为 default `859,737`、variant `880,736`，差值 `+20,999`；variant 多 1 个 provider 响应，wall time 少约 6.06 秒。单组结果只作探索性个案描述，不支持统计显著性或稳定节流结论。详见 `experiments/phase7b_probe_audit/prompt_ab_single_pair_v2_report_20260929.md`。

## 本轮代码清理范围

- Bash 工具通过执行前后工作区文件状态差异观测真实改动，并把路径和退出码贯穿事件、追踪和评测诊断；不从命令文本推测写入行为。
- Tracker 与 observer 共用已观测的工作区改动事实，按工具调用去重；shell 只有在观测到文件变化时才计入变更统计。
- 只对 POSIX Bash 启用 `pipefail`，保留原生 Windows shell fallback 的命令语义。
- 明确区分 provider 原始 token 分类、含缓存评测预算单位和 `context_pct`；含缓存 tokens 不是美元成本。
- `WIRE_PROTOCOL.md` 已重新生成并通过 `--check`。

## 验收记录

- 离线验收门：`experiments/phase7b_probe_audit/offline_acceptance_gate_v2_20260929.json`，状态 `PASS`，未调用 HC08 API。
- 新增和受影响的定向评测：29 passed；RTA collector：19 passed。
- 集成测试：100 passed；ruff、mypy、协议文档检查和 `git diff --check` 通过。
- 全量 unit 测试：478 passed，6 failed，15 errors。失败和错误集中在冻结的 HC v2/v3 identity guard，它们要求旧 R5 `runtime_baseline_hash`；本轮运行时实现变化后该哈希不同。未重基线、未修改冻结 guard。排除这两个冻结模块后为 476 passed、23 deselected。

## 清理边界

没有找到可证明为“未被计划、runner、报告或历史输出引用”的上述候选项，因此没有删除实验资料。新审计、新 runner 和新结果均以带版本的新文件并列落盘，避免改变旧实验的身份和结论。

## 后续离线更正与复核

- 新增 `docs/phase7b_hc02_prompt_ab_offline_correction_v1_20260929.md`：只用已保存的 HC02 一组配对数据重算 Bash 变更、首改前用量和验证间隔；原始 result/events/trace 与 comparison 的 SHA-256 均已记录，旧 HC08 审计 JSON 和报告未覆盖。
- worker 请求/结果、执行诊断、退出标记和会话事件改存到 Agent workspace 外的 control directory；历史 trace 诊断只剔除精确的 `.eval_execution_diagnostics.jsonl` 路径。结构化编辑与 Bash 源码修改使用独立指标，验证间隔明确为 trace record 序号差。
- 本轮复测：相关定向测试 43 passed；离线 `ScriptedProvider` 验收 PASS 且 `real_api_called=false`；Ruff 全部通过；`mypy src` 通过。HC v2 冻结测试模块单独运行时，14 个测试在 autouse fixture 阶段因旧 R5 `runtime_baseline_hash` 不匹配而报 setup error，另有 1 项按命令过滤；未更改冻结文件或哈希。
- HC08 旧审计中的 default appendix 计数由 worker 本地生成的空 appendix 文本得出，不能独立证明实际 provider 请求的完整 system 内容不含 variant appendix。详见更正说明的证据边界；旧审计及其原始报告保留。
- 未发现可安全删除的候选文件；旧 runner、冻结计划、审计 JSON、轨迹和结果保留原位。
