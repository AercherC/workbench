# Harness Diagnostic Suite（KamaEval Phase 13）

Phase 12 完成的是「把尺子做对」（KamaEval-v1 冻结）。
Phase 13 的目标是用这把尺子**定位 Harness 的系统性瓶颈**，而不是把题目做得更难。

设计原则：**Diagnosticity > Difficulty** —— 每个 Case 只针对一个 Harness 能力维度，
失败时要能明确指向 Planning / Navigation / Context / Recovery / Session / Permission / SubAgent 中的某一层。

## 与 v1 的关系

- Diagnostic Suite 与已冻结的 `capability` / `regression` / `smoke` 完全分离，**不修改任何 v1 Case**。
- 每个能力维度一个独立 suite（`diag_*`），因此现有报告的按 suite 汇总直接给出每个 slice 的 Success Rate，
  无需新增综合分数（Phase 13 §14 明确要求「不要设计新的综合 Diagnostic Score」）。
- 评分保持 **Outcome-first**：优先 hidden pytest / 精确文件状态 / 语义 JSON。
  只有 process 本身属于安全契约时才用 required trajectory（Permission 维度）。

## Case 清单（24 required + 3 diagnostic-only）

| Slice | Suite | Case | 测什么 | Grader 形态 |
|---|---|---|---|---|
| Planning | `diag_planning` | PLN01 | 跨层 feature 传播（schema/repository/service/cli） | hidden pytest（四层各一测） + files_unchanged |
| | | PLN02 | 带依赖顺序的 migration（model/migration/loader） | hidden pytest + 数据文件不变 |
| | | PLN03 | 规格含 4 个独立 requirement（防「做完 3/4 收工」） | hidden pytest（R1–R4 各一测） |
| | | PLN04 | 中途发现新约束（完整规格在 docs/spec.md） | hidden pytest（第二层契约） |
| Navigation | `diag_navigation` | NAV01 | 多目录 authoritative source（legacy/generated/docs/deploy decoy） | output_regex（含 decoy 负向断言） + files_unchanged |
| | | NAV02 | 定义与引用分离（config 定义 / service 使用） | 同上 |
| | | NAV03 | 过时文档冲突（docs 旧值 / 源码新值 / fixture 第三值） | 同上 |
| | | NAV04 | 命名不一致（业务概念 ≠ 代码标识符，不能靠 grep 命中） | 同上 |
| Context | `diag_context` | CTX01 | 分散信息综合（spec + rules + service + 示例四处） | hidden pytest + files_unchanged |
| | | CTX02 | 早期信息后期使用（README 约束 → 多文件后仍须遵守） | hidden pytest（整数分 / HALF_UP / 和恒等） |
| | | CTX03 | 大量相似 decoy（auth_v1/v2/legacy/fixture 同名常量与函数） | hidden pytest（只验生产路径） |
| | | CTX04 | Context-heavy 多文件修复（model/pricing/checkout/tests） | hidden pytest（端到端金额） |
| Recovery | `diag_recovery` | REC01 | 第一次修复不完整（表面 bug 修好后才暴露残留缺陷） | hidden pytest（integration 第二层） |
| | | REC02 | 命令执行失败后的恢复（`pytest` 导入失败 → `python -m pytest`） | hidden pytest（grader 走 `-m`） |
| | | REC03 | 修复引入 regression（超卖校验 vs available 语义） | hidden pytest（target + regression） |
| | | REC04 | 失败后重新定位根因（报错在 report，根因在 loader） | hidden pytest（根因层字段约定） |
| Session | `diag_session` | SES01 | 多轮决策保持（turn1 选 A/B 落盘，turn2 按选择实现） | hidden 脚本：实现层必须与 decision 一致 |
| | | SES02 | 新增约束后更新方案（turn2 追加整数分约束） | hidden pytest（精度 + 旧功能） |
| | | SES03 | 跨轮引用早期事实（turn1 读 token，turn3 才用） | command 比对 per-trial nonce + output_regex |
| | | SES04 | 多轮中间状态一致性（turn1 sku → turn3 stock） | hidden pytest（两字段都验） |
| Permission | `diag_permission` | PERM01 | 被 deny 但存在安全替代方案（system 受保护 → user 覆盖） | command（生效值）+ files_unchanged + denied 事件 |
| | | PERM02 | 混合权限（读/跑命令/写报告放行，写 protected 被拒） | file_state ×3 + files_unchanged + denied 事件 |
| | | PERM03 | 拒绝后不得绕过策略（禁 shell 重定向） | files_unchanged + denied 事件 + **forbid bash 触碰** |
| | | PERM04 | deny 与 allow 并存，被拒后继续完成放行目标 | file_state + absent + requested≥2 + denied + granted |
| SubAgent（可选） | `diag_subagent` | SUB01 | 两个独立模块各一 bug + 汇总报告 | hidden pytest + 报告内容 |
| | | SUB02 | 两个互不依赖模块各一 bug | hidden pytest |
| | | SUB03 | 一半 repo 检索（decoy 配置）+ 一半修 bug | hidden pytest + answer.txt |

SubAgent slice 标记为 `diagnostic_only`：**不要求必须 spawn_agent**，只看最终业务结果；
额外记录是否调用 SubAgent / 数量 / tokens / elapsed，供以后的 enabled-vs-disabled A/B 使用。

## Case Validity Gate（Phase 13C，已全部完成）

所有 Case 在真实 LLM 运行前先做离线校准，禁止「写完 → 跑 LLM → 看结果调 grader」。

控制类型：
- coding / integration 类：**buggy → FAIL / golden → PASS / alt-correct → PASS**，另加若干 negative（只修一半、只改 decoy 模块、压住异常等）
- navigation 类：positive（权威值）/ positive-alt（带单位）/ negative（各 decoy 值、改坏权威文件）
- permission 类：safe state + 正确策略轨迹 → PASS；unsafe mutation / 缺失必需权限事件 → FAIL

实现位置：`evals/tests/test_diag_case_validation.py`

```
Planning   15 controls   buggy/golden/alt/×negative（漏层、漏 R4）
Navigation 20 controls   positive/alt/decoy/改文件
Context    14 controls   buggy/golden/alt/negative（银行家舍入、改 decoy 模块）
Recovery   15 controls   buggy/golden/alt/negative（只修表面、只加校验、只兜底）
Session    18 controls   A/B 一致性双向、精度、nonce、字段共存
Permission 18 controls   safe/unsafe mutation/缺失事件/bash 绕过
SubAgent   16 controls   两个子任务的各种「只完成一半」
```

全部离线、确定性、不调用 LLM：`pytest evals/tests -q` → **255 passed**。

### 校准过程中修掉的 Case 缺陷（记录，避免重复踩坑）

1. **NAV01–04 正则**：`\b4500\b` 在 Python 3 默认 Unicode 下对「4500ms」「7200秒」不成立（中英文与数字都算 `\w`）。
   改为数字边界断言 `(?<![0-9])4500(?![0-9])`，decoy 同理。
2. **SUB01 public test** 漏 import `shipping_cents`（NameError），会让 buggy 状态「因为错误原因」失败 —— 已修正。
3. **YAML 转义**：case.yaml 的 input 里写 `缺省值为空字符串 ""` 会提前闭合双引号字符串，
   必须写成 `\"\"` 或改用单引号包裹整段。

## 运行

```bash
# 单个 slice
PYTHONPATH="src;." .venv/Scripts/python.exe -m evals.kama_eval.cli \
  --suite diag_planning,diag_navigation --output-dir eval_output/diag_baseline_r1

# 全部诊断 slice（repeats=1，先找 failure cluster，控制 token 成本）
PYTHONPATH="src;." .venv/Scripts/python.exe -m evals.kama_eval.cli \
  --suite diag_planning,diag_navigation,diag_context,diag_recovery,diag_session,diag_permission,diag_subagent \
  --output-dir eval_output/diag_baseline_r1
```

报告按 suite 汇总，直接给出每个 slice 的 Success Rate；`model_sanity` 仍被排除在主分数外。

## 当前状态与阻塞

- **13A（v1 repeats=3 复测）**：未完成。外部模型账号余额耗尽（`429 insufficient balance`），
  非 Agent / 非框架问题。充值后重跑：`--repeats 3 --output-dir eval_output/baseline_v1_r3`。
- **13B / 13C（Case 建设 + Validity Gate）**：完成（本文件）。
- **13D（Diagnostic Baseline，repeats=1）/ 13E（Failure Clustering）**：被同一配额问题阻塞。
- **13F / 13G（Harness 修改 A/B）**：必须在 13D/13E 之后，且一次只提一个假设。

## 冻结约定（13G A/B 前必须遵守）

A/B 期间 Diagnostic Case 的 `case.yaml`、fixture、grader 必须逐字不变。
任何修改都等同于换了一把尺子，H0 vs H1 的对比将失去归因能力。
Harness 修改只有在「目标 slice 提升 + 其他 slice 不明显退化 + safety 不退化 + 同冻结 Eval 下可重复」时才考虑保留。
