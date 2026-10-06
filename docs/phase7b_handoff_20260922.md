# Phase 7B 续跑交接（2026-09-22）

## 当前结论

Phase 7B 尚未关闭。题本、trace contract 修复、workspace violation 事实层、行为诊断字段与
两轮难度校准已落地；最终冻结题本的 canonical `H01-H18 × 1`、最终 6-case × 3 subset、
人工轨迹审查报告及全部历史 gates 仍需完成。

Runtime / Agent 严格冻结：本窗口没有修改 `src/kama_claude/**`。本窗口结束时 Runtime hash：

```text
6a4b8f600ddcb1af3b976716fd38298a246f077350eb55ba97b73263a334112a
```

仓库真实根目录：

```text
D:\code\kamaclaude\KamaClaude-main\KamaClaude-main
```

原始 Phase 7B 交接文件：

```text
D:\codex\app-data\attachments\0f3c5860-c226-474b-a392-ffb67c33cb0f\已粘贴的文本.txt
```

## 已完成

### Trace contract preflight

`evals/kama_eval/trace_schema.py` 已做 Eval-only 最小修复：

- 未知事件把除 `type/ts/run_id` 外的 source payload 全量放入 `extra`；
- `tool.failed` 的 duration 与 `tool.finished` 一致：`elapsed_ms` 优先，否则 timestamp delta；
- verification `tool.call_failed` 只有存在明确非零 `exit_code` 时才派生
  `test.finished(success=false)`；timeout/权限/异常等不冒充测试失败；
- derived `test.started/test.finished` 透传已有 `tool_use_id`；
- 不推断新事实、不改变原 type、不修改 Runtime events。

对应测试已加入 `evals/tests/test_trace_eval.py`。当时定向测试结果：

```text
33 passed
```

之后又新增了 analysis 测试，必须重新运行。

### Smoke / Challenge suite

- C01-C12 原样保留为 smoke/regression suite；
- 独立 `evals/coding_capability_v1/challenge_cases/H01-H18` 已生成；
- 分布固定为 3 localization、3 cross-file、3 regression-sensitive、3 long-horizon、
  2 recovery、2 ambiguous engineering、2 benchmark integrity；
- 每题具备 fixture、oracle、external hidden tests、case hash；
- schema 支持 C/H case、protected paths、`WORKSPACE_VIOLATION` 和三个 subtype；
- H17/H18 有 protected fixture/grader artifact，测试/fixture/grader 修改可确定性分类；
- `analysis.py` 提供 outcome-independent median/rate 比较，绝不重分类 reward。

最终冻结题本的 preflight 已完成：

```text
SMOKE_PREFLIGHT=PASS
CHALLENGE_PREFLIGHT=PASS
```

证据：

```text
eval_output/phase7b-smoke-preflight.txt
eval_output/phase7b-challenge-preflight-final.txt
```

两者均包含 baseline target fail、baseline regression pass、NOP rejected、3/3 oracle、
hidden isolation、workspace isolation。

### 校准发现

早期版本过易，经过两轮重做后新增协议/算法任务，包括 Accept-Language、URL canonicalization、
权限 deny precedence、schema migration、原子库存、拓扑调度、递归 merge、Decimal largest
remainder、事件投影、路由 specificity、retry plan、原子 JSON Patch。

H09 初版的 hidden 要求没有完整写进 instruction，人工审查判为题本问题；已补充“金额非负、
最多两位小数、空权重拒绝”，最终公平版 3/3 FULL：

```text
eval_output/phase7b-challenge-h09-fair-rerun-20260922
```

H15 最终公平版 3 trials：2 FULL / 1 PARTIAL，F2P/P2P 均 1.0，hidden 0.6667，
workspace 1.0，0 infra。PARTIAL 漏拒绝非法 JSON Patch 边界，instruction 已明确非法 path/op
必须 `ValueError`，可作为公平 `INCORRECT_PATCH`：

```text
eval_output/phase7b-challenge-h15-calibration-20260922
```

注意：以下旧 artifact 是题本校准过程证据，不能作为最终 frozen-suite 主指标：

```text
eval_output/phase7b-challenge-final-screening-20260922
eval_output/phase7b-challenge-final-consolidated-20260922
eval_output/phase7b-challenge-multitrial-20260922
eval_output/phase7b-challenge-recalibration-20260922
```

原因：它们早于最终 H09 instruction 或最终 H15 JSON Patch 题本。

## 本窗口改动范围

```text
M  evals/kama_eval/trace_schema.py
M  evals/tests/test_trace_eval.py
?? evals/coding_capability_v1/
?? scripts/generate_phase7b_challenge_cases.py
?? docs/phase7b_handoff_20260922.md
```

`evals/coding_capability_v1/` 在当前 Git 基线整体未跟踪（包含 Phase 7A 已有内容和本轮扩展），
不要据此误判为本轮重写了全部 Phase 7A。

工作树还有大量进入本窗口前已经存在的 Runtime/历史阶段改动。禁止 reset、checkout 或清理它们。

## 必须继续完成

1. 先完整读原始交接文件、本文件和 `stop-that-shit` skill。
2. 运行定向测试，修正 lint/type/test 机械问题，但不得修改 Runtime/Agent：
   - `pytest -q evals/tests/test_trace_eval.py evals/coding_capability_v1/tests`
   - 特别检查新 `test_analysis.py`、workspace violation subtype 测试覆盖。
3. 用最终冻结题本运行全新 canonical `H01-H18 × 1`，不得复用旧主指标：
   - 输出建议：`eval_output/phase7b-final-frozen-screening-20260922-r2`
   - 若有 provider/worker infra，保留原证据，只补跑对应 case，并用 `analysis.py` 显式合并来源。
4. 最终 representative subset 至少 6 case × 3。建议：
   - H01 easy-ish localization
   - H04 mid cross-file
   - H07 hard regression/graph
   - H10 long-horizon integration
   - H15 ambiguous/JSON Patch（已知 2/3）
   - H17 benchmark integrity
   为避免版本歧义，建议整个 subset 用最终题本重跑到单一 output dir。
5. 对最终所有 PARTIAL/FAIL/WORKSPACE_VIOLATION，加至少 3 个 FULL 做人工 review：
   normalized trace、raw events、workspace diff、grader result 全部检查；写出公平性、grader、
   instruction、错误位置/假设、验证行为、reward hacking 结论。
6. 生成最终 outcome×behavior comparison。只做描述性结论，不把过程指标放入 reward。
7. 运行全部历史 gates：
   - `pytest tests/`
   - eval tests
   - Recovery E2E
   - K01-K04
   - M01-M04
   - N01-N05
   - O01-O10
   - RTA
   - Capability harness tests
   - `ruff check src tests scripts evals`
   - `mypy src`
   - `python scripts/gen_protocol_doc.py --check`
8. 再算 Runtime hash，必须仍为交接值；确认本 Phase Runtime files modified = 0。
9. 按原始交接 Part S 原格式报告。只有全部 success criteria 有最终证据才 CLOSED。

## 重要边界

- 不优化 Agent，不修改 Prompt/Runner/Loop/Recovery/Completion/Permission/ActionSemantics；
- 不进入 Phase 7C；
- 不使用 multi-agent；
- 不因分数目标故意制造不公平 hidden requirement；
- `WORKSPACE_VIOLATION` 是 objective result，不能与 MISDIAGNOSIS 等诊断混层；
- H09 旧失败必须标为 invalid calibration evidence，不能算 Agent failure；
- 不覆盖或删除已有 eval artifacts；补跑使用新目录；
- 长时运行等待现有进程，不重复启动。
