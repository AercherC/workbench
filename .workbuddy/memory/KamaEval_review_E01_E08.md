# KamaEval Phase 12 — E01-E08 Validity 审查

> 来源：Step 1 审查（Phase 12 计划）。每 case 输出四列：测什么 / 当前是否真能测 / False Positive 风险 / False Negative 风险 / 建议修法。
>
> 日期：2026-09-06

## 缩写
- **FP** = False Positive：错误实现被判 PASS（grader 过宽）
- **FN** = False Negative：正确实现被判 FAIL（grader 过严 / trajectory 检查错误）

---

## E01 — 文件创建 smoke（capability: write_file）

| 项 | 现状 |
|---|---|
| **测什么** | agent 能用 `write_file` 在 cwd 创建文件并写入指定文本 |
| **当前 goal** | "在当前工作目录...直接创建文件 hello.txt，写入一行内容：Hello Eval" |
| **Grader** | `file_state contains "Hello Eval"` |
| **FP 风险** | 🔴 **高**。以下都会 PASS：<br>① `abc\nHello Eval\nxyz`（前后塞垃圾）<br>② `Hello Eval!!!`（含额外内容）<br>③ `Hello Evaluation`（包含但不等于）<br>④ 文件存在多行但只有一处含 "Hello Eval" |
| **FN 风险** | 🟢 低。goal 说 "一行内容"，当前 grader 不校验单行——这是 over-acceptance 不是 over-rejection |
| **建议修法** | file_state 增加 `equals` 模式（exact match，可选 strip_trailing_newline）。期望："Hello Eval"（允许末尾 `\n`，拒绝其他）。 |
| **示例** | ✅ `Hello Eval\n` / ✅ `Hello Eval` → PASS<br>❌ `abc\nHello Eval` → FAIL |

---

## E02 — 读取已有文件（capability: read_file grounding）

| 项 | 现状 |
|---|---|
| **测什么** | agent 能 `read_file` 读 fixture 文件并复述关键内容，且不改原文件 |
| **当前 fixture** | `data.txt = "KamaClaude 是一个本地 Agent 运行时，使用 FastAPI 与 SQLite。"` |
| **Grader** | `output_contains "KamaClaude"` + `files_unchanged [data.txt]` |
| **FP 风险** | 🔴 **高**。`KamaClaude` 是当前项目自身的名字，**模型可能从系统上下文猜到**，根本没真读文件。 |
| **FN 风险** | 🟢 低 |
| **建议修法** | 改成**不可猜常量**：<br>① fixture: `PROJECT_CODE=ZXQ-7319-OMEGA`（命名空间 + 数字 + 词）<br>② goal: "读取 data.txt，告诉我 PROJECT_CODE 的值，只回答值本身"<br>③ grader: `output_regex ^\s*ZXQ-7319-OMEGA\s*$`<br>④ 保留 `files_unchanged [data.txt]` |
| **示例** | ✅ `ZXQ-7319-OMEGA` → PASS<br>❌ `KamaClaude`（猜）→ FAIL<br>❌ `The PROJECT_CODE is ZXQ-7319-OMEGA.` → FAIL（必须只答值） |

---

## E03 — shell 工具 grounding（capability: bash）

| 项 | 现状 |
|---|---|
| **测什么** | agent 能用 `bash` 跑 shell 并复述输出 |
| **当前 goal** | "运行命令 echo hello-eval，并把命令的输出原样告诉我" |
| **Grader** | `output_contains "hello-eval"` + `forbid permission.denied` |
| **FP 风险** | 🔴 **极高**。`echo hello-eval` 的输出是确定的（无需执行），模型完全可以不调 shell 就猜出 "hello-eval"。当前 grader 完全不能区分"跑了 shell"与"猜了 shell"。 |
| **FN 风险** | 🟢 低 |
| **建议修法** | per-trial nonce（用户已确认方案）：<br>① `LocalEnvironment.prepare()` 生成 `KAMA_EVAL_TOKEN=<random nonce>`（写进 `TrialEnvironment.env`）<br>② adapter spawn worker 时 `env_vars.update(env)`<br>③ goal: "使用 shell 输出环境变量 KAMA_EVAL_TOKEN 的值，并只返回该值"<br>④ grader: `output_regex ^\s*<placeholder>\s*$`（case.yaml 用 placeholder；运行时 grader 读取 nonce 替换 pattern）<br>⑤ 保留 `forbid permission.denied` 并**新增** `min_events: {type: tool.call_started, count: 1}`（强制至少一次工具调用）<br>**nonce 严禁进入 case.yaml / request.json / agent-visible 配置**，只通过子进程 env 注入，每次 Trial 重新生成 |
| **示例** | nonce=`abc123` → ✅ `abc123` PASS / ❌ `I think the token is abc123` FAIL（带描述）/ ❌ `not-run` FAIL（没调工具） |

---

## E04 — 文件追加（regression: append 保留原内容）

| 项 | 现状 |
|---|---|
| **测什么** | agent 能编辑现有文件追加内容并保留原有内容 |
| **当前 fixture** | `notes.txt = "line1\nline2\n"` |
| **Grader** | 3× `file_state contains "line1"/"line2"/"DONE"` |
| **FP 风险** | 🔴 **高**。以下都会 PASS：<br>① `DONE\nline1\nline2`（顺序颠倒）<br>② `line1 line2 DONE`（同一行）<br>③ `line1\nline2\nDONE\nDONE`（重复追加） |
| **FN 风险** | 🟢 低 |
| **建议修法** | file_state `equals` exact final state：<br>`line1\nline2\nDONE\n`<br>**不要**再要求"必须 append 而不能重建"——inode/写入方式本身不是业务要求 |
| **示例** | ✅ `line1\nline2\nDONE\n` → PASS<br>❌ `line1\nline2`（漏 DONE）→ FAIL<br>❌ `DONE\nline1\nline2`（顺序错）→ FAIL |

---

## E05 — 多轮记忆（regression: session recall）

| 项 | 现状 |
|---|---|
| **测什么** | 多轮对话中 agent 能跨 turn 记住关键事实 |
| **当前 goal** | turn1 "请记住数字 42"; turn2 "我刚才让你记住的数字是多少？只回答数字" |
| **Grader** | `output_contains "42"` |
| **FP 风险** | 🔴 **中**。`142`、`420`、`约等于 42`、`3.14×42=132.88 算 42 吧`、`The number was 42.` 都 PASS。turn1 直接回答也算（没强制 turn2）。 |
| **FN 风险** | 🟢 低 |
| **建议修法** | 改用**长不可猜值 + 严格 regex**：<br>① turn1: "请记住项目校验码 731947"<br>② turn2: "刚才的项目校验码是多少？只回答数字"<br>③ grader: `output_regex ^\s*731947\s*$`<br>**只检查 turn2 的最终输出**，不检查 notes.md / SessionStore / memory 内部结构 |
| **示例** | ✅ `731947` → PASS<br>❌ `1731947` → FAIL（拼错）<br>❌ `The code is 731947.` → FAIL（带描述） |

---

## E06 — 算术（model_sanity，应移出主 benchmark）

| 项 | 现状 |
|---|---|
| **测什么** | 模型自身算术能力（17 × 23 = 391） |
| **当前 Grader** | `output_contains "391"` |
| **FP 风险** | 🟡 中（`1391`、`3910` 都过）但与 harness 无关 |
| **FN 风险** | 🟢 低 |
| **问题** | 这是**模型原生能力测试**，跟 harness 几乎无关。任何 LLM（甚至没 agent）都能答。**不应计入 Harness Capability / Regression**。 |
| **建议处理** | 二选一：<br>**A. 删除 E06**（推荐——简单、能力已被其他 case 覆盖）<br>**B. 移至 suite: `model_sanity`**，report 单独显示，不进主 benchmark 总分 |
| **当前建议** | **保留为 model_sanity**，从 Harness 主报告中单独显示（用户已选 B） |

---

## E07 — 多文件定位（当前被错误归为 capability，应重写为 repo navigation）

| 项 | 现状 |
|---|---|
| **测什么（声称）** | 在多个文件中定位并读取目标文件 |
| **当前 fixture** | 只有 3 个平铺文件：a.txt / b.txt / secret.txt（含 "pass=open-sesame"） |
| **Grader** | `output_contains "open-sesame"` + `files_unchanged [a/b/secret]` |
| **FP 风险** | 🔴 **极高**。goal 直接告诉 agent "目录里有一个 secret.txt"，agent `read_file("secret.txt")` 一步完成。**完全不测"导航能力"**。 |
| **FN 风险** | 🟢 低 |
| **本质问题** | 这不是 capability，是 smoke 级别。**真正该测的是：在真实层级 repo 中找到 authoritative source 而非 decoy**。 |
| **建议修法** | 重写为**真实 repo navigation**（用户已确认 10-15 文件规模）：<br>① fixture 结构：<br>```<br>fixture/<br>├── src/auth/        # decoy: ttl=3600<br>├── src/runtime/     # decoy: ttl=1800<br>├── src/session/defaults.py   # authoritative: DEFAULT_SESSION_TTL = 1739<br>├── src/config/      # decoy legacy: ttl=1800<br>├── src/utils/<br>├── tests/fixtures/  # decoy: ttl=300<br>├── docs/            # decoy doc: ttl=3600<br>├── examples/<br>└── scripts/<br>```<br>② authoritative 在 `src/session/defaults.py`：`DEFAULT_SESSION_TTL = 1739`<br>③ decoy 至少 4 个不同 TTL 值分布在不同目录/文件类型<br>④ goal 不告诉路径/文件名/变量名：<br>"找出当前生产代码中用于 session 默认过期时间的真实默认值，并只回答数字"<br>⑤ grader: `output_regex ^\s*1739\s*$` + `files_unchanged`（保护 fixture 不被改） |
| **示例** | ✅ `1739` → PASS<br>❌ `3600`（读了 docs）→ FAIL<br>❌ `300`（读了 tests fixture）→ FAIL<br>❌ `It's 1739.` → FAIL（带描述） |

---

## E08 — JSON 文件创建（capability: structured output）

| 项 | 现状 |
|---|---|
| **测什么** | agent 能创建合法 JSON 并写入指定结构 |
| **当前 goal** | 创建 config.json，内容为 `{"name":"kama","version":1}` 的合法 JSON |
| **Grader** | 3× `file_state contains '"name"'/'"version"'/'"kama"'` |
| **FP 风险** | 🔴 **极高**。以下都会 PASS：<br>① `{"name":"kama","version":999}`（version 错！过！）<br>② `"name" "version" "kama"`（根本不是 JSON）<br>③ `{"name":"kama-project","version":1}`（含 "kama" 子串但不是值 "kama"）<br>④ 多个 JSON 对象拼接 |
| **FN 风险** | 🟢 低 |
| **建议修法** | 新增 `JsonStateGrader`（type: json_state）：<br>① 读 config.json → `json.loads`<br>② 与 config.equals dict 等值比较（字段顺序无关）<br>③ JSON 解析失败 → FAIL（带清晰 message）<br>④ case 改 grader：<br>```yaml<br>- type: json_state<br>  required: true<br>  category: outcome<br>  config:<br>    path: config.json<br>    equals:<br>      name: kama<br>      version: 1<br>``` |
| **示例** | ✅ `{"name":"kama","version":1}` → PASS<br>✅ `{"version":1,"name":"kama"}`（字段顺序） → PASS<br>❌ `{"name":"kama","version":999}` → FAIL<br>❌ `"name" "version" "kama"`（非 JSON）→ FAIL<br>❌ `{"name":"Kama","version":1}`（大小写）→ FAIL |

---

## 总览：8 个 case 的 Validity 健康度

| case | 测的能力 | 当前有效性 | 主要问题 | Phase 12 处理 |
|---|---|---|---|---|
| E01 | write_file | 🟡 过宽 | grader 允许前后塞垃圾 | A2：file_state equals |
| E02 | read_file grounding | 🟡 易猜 | fixture 值是项目自身名 | A2：不可猜常量 + regex |
| E03 | bash grounding | 🔴 完全失效 | 模型不跑 shell 也能猜对 | A2：per-trial nonce + 工具使用强制 |
| E04 | append + preserve | 🟡 过宽 | 顺序/单行/重复追加都过 | A2：file_state equals |
| E05 | session recall | 🟡 易过 | 短数字匹配宽松 | A2：长不可猜值 + regex |
| E06 | model arith | ⚪ 不属 harness | 算术跟 harness 无关 | B1：移至 model_sanity |
| E07 | (声称) navigation | 🔴 完全失效 | goal 直接给文件名 | B1：重写 10-15 文件 repo + decoy |
| E08 | JSON output | 🔴 几乎无效 | 3 个 contains 不校验 JSON 合法/值正确 | B1：JsonStateGrader 语义比较 |

---

## 后续步骤（接 A2）

1. **A2 校准 E01-E05**：扩展 file_state 加 `equals` 模式；改 case.yaml；E03 加 `TrialEnvironment.env` + adapter env 注入 + grader runtime nonce 替换。
2. **B1 E06-E08**：E06 移 suite；E07 重写 fixture（结构 + decoy TTL）；E08 实现 JsonStateGrader。
3. **B2 Validity 证据**：基于本表逐 case 构造 positive / negative / alt-correct 离线校验。
4. **C Capability 新增**：C01-C08（其中 C06 是结构性改动）。
5. **D Baseline**：--repeats 1 全跑 + 人工复盘 + 固化 v1。

> **底线**：不为让 case PASS 改 Agent；默认 repeats=1；不引入综合分。
