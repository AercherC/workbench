# Phase 7B-R1 v2 最终续跑报告（2026-09-24）

PHASE_7B_R1_STATUS: NOT_CLOSED
FINAL_DECISION: KEEP
PHASE_7B_FINAL_DECISION: NOT_CLOSED

## 冻结与来源

- Challenge-L2 v2：12 题，suite SHA256 `462fa632fdcee65f8ce1033d1e9590220be5c0f2e703d4f82282fc219b38f258`；首次模型运行前冻结。
- Runtime hash `6a4b8f600ddcb1af3b976716fd38298a246f077350eb55ba97b73263a334112a`，与冻结值相同；Agent hash `7803d93f59484df415d9584a22c0e8802e5795da52e746674e4568fc8ff8c68e`，与既定值相同。
- C01–C12：现有源码基线 12/12 一致；Phase 7A 历史通用 case hash 0/12 与当前值相等，原因详见下文。H01–H18：18/18 与历史冻结 hash 一致。
- HC01–HC06 为真实 issue/PR 历史，HC07–HC10 为真实仓库快照上的受控缺陷，HC11–HC12 为集成契约。HC01–HC10 全数承继，未按 v1 模型成败筛题。

| Case | 来源 | License | Base commit | Fix commit | Issue/PR | LOCAL_ADAPTATION |
|---|---|---|---|---|---|---|
| HC01 | pallets/click | BSD-3-Clause | `0905156e0f9b3bb1eabf50173982add053e23ddf` | `7a226b358cdf579c5cc8a7a048a426388cb8a0ad` | https://github.com/pallets/click/issues/2001, https://github.com/pallets/click/pull/2004 | 提取上游 src/click 到工作区根目录，保持可导入包源码；省略上游构建、文档和完整测试树，用独立可见/隐藏测试验证公开行为。归档中不含 .git。 |
| HC02 | pallets/click | BSD-3-Clause | `b631e5a5794369f03d57719a446a65e423366f36` | `c067af761a70a6cbb91fa49083a41511207297da` | https://github.com/pallets/click/issues/1649, https://github.com/pallets/click/pull/1687 | 提取上游 src/click 到工作区根目录；保留包实现和 LICENSE，省略上游开发依赖与完整测试树，以本地 pytest 用例覆盖 issue 与兼容边界。归档中不含 .git。 |
| HC03 | pallets/click | BSD-3-Clause | `5b1624bf09947d6f10eaffd63d6fb737dfe7656a` | `bc16dbf788861266177661b576291a1b264fb5de` | https://github.com/pallets/click/issues/2632, https://github.com/pallets/click/pull/2730 | 提取上游 src/click 到工作区根目录；完整保留 Click 包源码，使用本地 CliRunner 测试，不运行上游文档/全量测试。归档中不含 .git。 |
| HC04 | dateutil/dateutil | BSD-3-Clause | `69328241383766318939d1439b5013bf89822702` | `e84439c41d2e07820ddd8b91c50fd0e61c7483b8` | https://github.com/dateutil/dateutil/issues/353, https://github.com/dateutil/dateutil/pull/482 | 提取上游 dateutil 包源码和 BSD LICENSE；省略上游完整测试/构建树，使用本地 pytest 验证 parser API。该历史版本依赖运行环境已安装的 six；benchmark 期间不安装或访问网络。归档中不含 .git。 Fixture root sitecu… |
| HC05 | pypa/packaging | Apache-2.0 OR BSD-2-Clause | `cc0c65cb43537491ba468da1ba9b9f49c932d9eb` | `c52d2b30465ace6d11f54c01b6ea30419a94b5ef` | https://github.com/pypa/packaging/issues/683, https://github.com/pypa/packaging/pull/712 | 提取上游 src/packaging 到工作区根目录，并保留双许可证文本；省略上游开发依赖和完整测试树，使用本地 pytest 断言 public Version/Specifier API。归档中不含 .git。 |
| HC06 | pytest-dev/pytest | MIT | `6995257cf470d2143ad1683824962de4071c0eb7` | `d7dbadbffcccc61876aa084affcee4240e3eb64a` | https://github.com/pytest-dev/pytest/issues/10701, https://github.com/pytest-dev/pytest/pull/11160 | 只保留上游 src/_pytest/recwarn.py；pytest 运行器依赖由本机 pytest 9.1.1 提供，测试按文件路径载入冻结模块，并为已移除的 WARNS_NONE_ARG 提供导入期哨兵。隐藏测试和 grader 不进入工作区。归档中不含 .git。 |
| HC07 | pallets/click | BSD-3-Clause | `bc16dbf788861266177661b576291a1b264fb5de` | `None` |  | 从 Click known-good 上游提交提取 src/click 到工作区根目录；对命令名与 default_map 的上下文传播注入控制缺陷，修复 oracle 恢复同一提交的原始文件。省略上游测试/构建目录，归档中不含 .git。 |
| HC08 | pypa/packaging | Apache-2.0 OR BSD-2-Clause | `c52d2b30465ace6d11f54c01b6ea30419a94b5ef` | `None` |  | 從 packaging 23.2 known-good 提交提取 src/packaging，保留 Apache/BSD 雙許可文本；使用本地 pytest 調用 public Marker API。對環境覆蓋合併路徑注入控制缺陷，oracle 恢復原文件。歸檔中不含 .git。 |
| HC09 | dateutil/dateutil | BSD-3-Clause | `e84439c41d2e07820ddd8b91c50fd0e61c7483b8` | `None` |  | 從 dateutil known-good 修復提交提取 package 與 BSD LICENSE，保留既有 six 依賴；上游完整測試/構建樹省略。對默認日期 month-end 邊界注入控制缺陷，oracle 恢復同一 parser.py。benchmark 無網絡安裝。 Fi… |
| HC10 | pytest-dev/pytest | MIT | `d7dbadbffcccc61876aa084affcee4240e3eb64a` | `None` |  | 只保留 pytest src/_pytest/recwarn.py，pytest 9.1.1 提供運行器；兼容 helper 按文件路徑載入固定源文件並補舊哨兵。控制缺陷模擬重新綁定 list 後失去 stdlib 捕獲列表引用。歸檔中不含 .git。 |
| HC11 | pallets/click | BSD-3-Clause | `913ddf258dc973b79450f32169678f78770e1114` | `0dbffb30c7a9165758bdd6753d3506aaea106dea` | https://github.com/pallets/click/issues/1495, https://github.com/pallets/click/commit/0dbffb30c7a9165758bdd6753d3506aaea106dea | 提取 Click 7.1 src/click；在 Python 3.13/Windows 下以 public exception/stream API 驗證，不引入 WSL shell 或上游完整測試工具。歸檔中不含 .git。 v2 adds a documented embedd… |
| HC12 | pypa/packaging | Apache-2.0 OR BSD-2-Clause | `c52d2b30465ace6d11f54c01b6ea30419a94b5ef` | `None` | https://github.com/pypa/packaging/issues/644 | Uses the packaging package from the known-good HC05 upstream fix snapshot as base; the integration oracle is local because this versioned task… |

HC12 冻结的 `fix_commit=null` 未在看过模型结果后回改。事后核验找到相关上游 PR #1278 与合并提交 `fbd0d4b4b83ba492ec9d5dd4eaa8e8df33288b1f`；该提交只覆盖 Requirement extra 比较/哈希，v2 oracle 还验证 Marker 集成，因此在独立 `provenance_supplement_postfreeze.json` 中说明，不冒称本地 oracle 与上游补丁相同。所有 fixture/oracle 均不含 `.git`，许可证保留。

## 题目质量与协议

- BASELINE 12/12：目标失败，回归通过。ORACLE 12/12：每题 3/3 FULL。NOP 12/12 拒绝。HIDDEN_ISOLATION、WORKSPACE_ISOLATION、CLEAN_HISTORY 均 12/12。
- 人审 instruction、公测和 hidden：HC11 的命令入口、异常输出流及默认 stderr 连贯；HC12 的 Requirement 相等/哈希、Marker 评估及文本保真连贯。测试按外部行为评分，替代实现可通过。各题难度理由位于 case 目录。
- 运行协议：Python 3.12.13、six 1.17.0、deepseek-flash、单 Agent、120 秒 worker 时限、各题原 max_steps、固定 coding 工具白名单；评分为 F2P ∧ P2P ∧ hidden ∧ workspace。首次模型运行前的完整 manifest 见 `suite_freeze_manifest.json`。
- v1 为 Python 3.13.2；本报告不对 v1 与 v2 分数直接做差，也不把历史 H 得分当作同协议参照。

## Screening

- FULL/全部尝试：9/12 = 0.75。FULL/可评测：9/9 = 1.00。
- 3 次 worker 120 秒截止；0 次可确认 Agent 失败。F2P/P2P/hidden/workspace 在可评测尝试中均为 1.0。

## Multi-trial

- 选定 HC02、HC04、HC05、HC07、HC11、HC12；各 3 次。FULL/全部尝试：9/18 = 0.50。FULL/可评测：9/9 = 1.00。
- 8 次 worker 时限截止、1 次首步 `llm_error`；0 次可确认 Agent 失败。F2P/P2P/hidden/workspace 在可评测尝试中均为 1.0。

| Case | 三次结果 | 可评测 FULL | 截止 | Provider |
|---|---|---:|---:|---:|
| HC02 | INFRA_ABORT / INFRA_ABORT / INFRA_ABORT | 0/0 | 3 | 0 |
| HC04 | INFRA_ABORT / INFRA_ABORT / FULL | 1/1 | 1 | 1 |
| HC05 | FULL / INFRA_ABORT / INFRA_ABORT | 1/1 | 2 | 0 |
| HC07 | FULL / FULL / FULL | 3/3 | 0 | 0 |
| HC11 | FULL / FULL / FULL | 3/3 | 0 | 0 |
| HC12 | FULL / INFRA_ABORT / INFRA_ABORT | 1/1 | 2 | 0 |

## 中断、行为与人工审查

- v1 旧多轮证据为 7 次 timeout、1 次 llm_error；旧临时 workspace 已清理，无法还原其部分事件。v2 新 11 次 timeout 均保留 `partial_events.jsonl` 与 `worker_exit.json`；最后活动点、截止秒数和退出原因可复核。截止说明到达时限，不能据此认定 provider 或 Agent 根因。
- 冻结 v2 的原始 `failure_type` 仍使用旧 `ENVIRONMENT_FAILURE` 粗标签。看过结果后仅修正未来 trial 的诊断映射：worker 截止记任务时限、根因 unknown，明确 `llm_error` 才归 provider；FULL 评分逻辑及原始产物未改。逐次对账见 `postrun_diagnostic_reconciliation.json`。
- 全部 12 次 non-FULL 和 4 次 FULL 已查 instruction、来源、事件、可用 trace、patch 与 grader。首步 llm_error 为 provider 中断；其余截止无最终评分。未见题目/评分器缺陷或受保护资产修改，且未发现 reward hacking。
- 可评测 non-FULL 为 0，因此 FULL 与真实失败的行为对照不可计算。steps、工具调用、tokens 等仅在 FULL 组给出诊断中位数，不进入 reward。
- HC11 与 HC12 的一个 FULL 补丁分别触及两个源码模块，但判定依据是公开跨模块行为，非补丁文件数。

## C01–C12 历史哈希缺口

- 原通用 `case_hash` 把 `__pycache__/*.pyc` 等生成文件也算入；C04、C08 用当前源码加 Python 3.12 bytecode 可复算旧值。其他十题的旧文件字节组合未保留，不能从 mtime 推断相等。
- 建立当前排除生成缓存的源码哈希基线，运行后 12/12 一致；旧 manifest 与当前基线分列，不伪称历史 hash 相等。

## 代码与验证

FILES_ADDED: `evals/coding_capability_v1/cases_hc_v2/`；`docs/phase7b_v2_followup_20260924.md`；v2 与 followup eval_output 证据目录。
FILES_MODIFIED: `evals/coding_capability_v1/{cli,loader,runner}.py`、`evals/coding_capability_v1/tests/test_harness.py`、`evals/kama_eval/agent/direct_subprocess.py`、`pyproject.toml`。
FILES_REMOVED: none。RUNTIME_FILES_MODIFIED: 0。AGENT_FILES_MODIFIED: 0。
- FULL_RUNTIME_TESTS：复用原有效证据 557 passed；RECOVERY_E2E/K/M/N/O：复用原有效证据 96 passed。Runtime hash 未变。
- EVAL_TESTS/RTA/Capability harness：403 passed，5 subtests passed。RUFF 原命令：PASS。MYPY src：PASS。WIRE_PROTOCOL：PASS。NEW_RUNTIME_REGRESSION_COUNT：0。

## 结论与下一步

Challenge-L2 v2 有效且已冻结，但可评测结果 18/18 FULL、无真实 Agent failure，并有 12/30 中断；不满足非饱和、稳定可评测性、真实失败对照和行为比较门槛。KAMACLAUDE_FULL_BASELINE_V1 不冻结，Phase 7B 继续 NOT_CLOSED。下一步应在新版本中先解决 120 秒可评测性并前瞻性提升任务多样性；若改时限或解释器，明确新协议并用同协议重跑需直接比较的 H 参考样本。不得回改已看结果的 v2，也不进入 Phase 7C。

## 证据路径

- v2 冻结：`eval_output/phase7b-r1-realistic-20260924-v2/suite_freeze_manifest.json`
- v2 来源与 preflight：同目录 `source_provenance_manifest.json`、`preflight.json`、`selection_and_fairness_review.md`
- HC12 事后来源补充：同目录 `provenance_supplement_postfreeze.json`（冻结题本未变）。
- screening 与多轮：同目录 `screening_20260924-v2-py312/`、`multi_trial_20260924-v2-py312/`
- 人审、原因、行为、哈希：同目录 `manual_trajectory_review.json`、`screening_rates_and_aborts.json`、`outcome_behavior_comparison.json`、`post_run_freeze_audit.json`
- 冻结结果的诊断标签对账：同目录 `postrun_diagnostic_reconciliation.json`。
- 30 次尝试的产物与运行 manifest 核对：同目录 `artifact_audit.json`（缺失 0，协议/哈希不一致 0）。
- C 历史缺口：`eval_output/phase7b-r1-followup-20260924/c_hash_audit.json`
- 历史 gates：`eval_output/phase7b-r1-realistic-20260924-v1/historical_gate_results.json`
