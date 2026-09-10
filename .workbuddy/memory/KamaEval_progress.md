# KamaEval v0 实现进度（可续做）

来源：《KamaEval v0：完整架构与 Codex 执行计划》（用户粘贴的长文档）
目标：在 KamaClaude 项目里实现第一版 Agent Eval（外部测试层，不修改 Agent 核心）。
落点目录：`evals/kama_eval/`（包）、`evals/cases/`、`evals/tests/`

## 全局约束（必须遵守）
- **不过度兜底**：不滥用 try/except 吞错；不在已 schema 校验的输入上重复 None 防御；
  框架自身异常（loader 读不到、grader 文件丢失、worker 崩）冒泡由 EvalRunner 标为 `infra_error`。
- Agent 核心（AgentRunner/AgentLoop/EventBus/Session 等）**不许为迎合 Eval 而改动**。
- Trial workspace 互相隔离，主 EvalRunner 禁止全局 `os.chdir()`。
- 默认 `repeats=1`；Trial PASS = 所有 required grader 通过；optional 不影响 PASS。
- 优先 deterministic grader，不做 LLM Judge。

## Phase 状态
| Phase | 内容 | 状态 | 产出文件 |
|---|---|---|---|
| 1 | Schema + Loader | 完成 | schema.py, loader.py（import + discover 验证通过） |
| 2 | LocalEnvironment | 完成 | environment/base.py, environment/local.py（tempfile 隔离 + fixture 复制 + 初始快照） |
| 3 | AgentAdapter + Worker | 完成 | agent/base.py, agent/direct_subprocess.py, worker.py（子进程真实 AgentRunner 端到端跑通：创建 hello.txt 成功，events.jsonl 落盘正确） |
| 4 | Recorder | 完成 | recorder.py（manifest/agent_result/stdout/stderr/events 复制） |
| 5 | Graders | 完成 | graders/base.py + output/command/file_state/invariant/event_policy（build_grader 工厂） |
| 6 | TrialRunner | 完成 | trial.py（prepare→run→graders→TrialResult→record→cleanup，异常标 infra_error） |
| 7 | EvalRunner + repeats | 完成 | runner.py（EvalRunner.run_cases，跨 repeats 聚合） |
| 8 | Metrics + Report | 完成 | metrics.py（extract_metrics/aggregate_case，MIN_RELIABLE_REPEATS=3）、report.py（Markdown） |
| 9 | CLI | 完成 | cli.py（--case/--suite/--repeats/--environment/--keep-workspace/--output-dir） |
| 10 | 8 个初始 Case E01-E08 | 完成 | cases/smoke(E01-E03), regression(E04-E06), capability(E07-E08) 全量跑通 8/8 |
| 11 | DockerEnvironment | 接口预留（不在 v0 实现） | environment/docker.py 暂缓 |
| T | Eval 框架自测 | 完成 | evals/tests/ 19 个用例全过（loader/graders/environment/recorder/metrics） |

## 已确认复用的现有接口
- `AgentRunner(config, *, bus, provider, runs_dir, trace, permission_manager, mcp_manager)`
  `.run_and_capture(goal, *, run_id, session, store, system_prompt_override, tool_whitelist) -> RunOutcome(status, result, reason)`
- `SessionManager(store, runner_factory, bus, provider=None)`：`.create(mode,title)`、`.send_message(sid, content, *, run_id)`、`list_sessions()`
- `SessionStore(root)`：`.session_dir(sid)`、`.runs_dir(sid)`、`.read_messages(sid)`、`.append_message(...)`、`.read_notes(sid)`、`.write_meta`、`write_compacted`
- `EventWriter(path)`：每个 run 的 events.jsonl 由 AgentRunner 在 `run_path/events.jsonl` 写入（`run_path = store.runs_dir(sid)/run_id` 或 `runner._runs_dir/run_id`）
- `ExecutionContext`：多轮复用靠 SessionManager（thread 追加）
- `get_config()`、`make_provider(model)`、PermissionManager 构造（见 app.py）
- worker 用独立 subprocess，cwd= trial workspace，`python -m evals.kama_eval.worker request.json result.json`

## 关键设计决策（执行中记录）
- 多轮：worker 内建 SessionManager（store 根 = trial/workspace 下的 `.eval_sessions`），顺序 send_message 复用同一 session thread。
- AgentRunArtifact.outputs 取 RunOutcome.result（单轮）或每轮 result 列表。
- events 路径：从 run_path 收集 events.jsonl（worker 已知 run_ids）。
- 诊断指标从 events.jsonl 的 step.* / tool.* / llm.usage 提取。

## 环境提示
- 跑测试用 `.venv/Scripts/python.exe -m pytest evals/tests -q`（需带 PYTHONPATH=src 或 evals 包可导入）
- ruff/mypy 同前；config.py 有 11 处既有 E501 与本任务无关

## 已验证的关键事实（2026-09-06）
- 包名是 `evals.kama_eval`（不是 `kama_eval`）。所有内部 import、worker 子进程、`-m evals.kama_eval.worker` 都用 `evals.kama_eval.*` 全限定名；`evals/__init__.py` 与 `evals/kama_eval/__init__.py` 已加。
- worker 子进程真实跑通：PYTHONPATH=项目根+src，`python -m evals.kama_eval.worker req.json res.json`，cwd=workspace，KAMA_TRACE_ENABLED=0。AgentRunner(permission_manager=None) 在隔离 workspace 内自动放行工具（invocation.py 在 permission_manager=None 时跳过权限检查，不会挂起）。
- 多轮：worker 内手动 `store.append_message(sid,"user",turn)` 后再 `runner.run_and_capture(turn, session=session, store=store)`，复用同一 session thread。
- 端到端实测：全部 8 个 case（E01-E08）单 repeat 跑通，8/8 pass；19 个框架单测全过。
- 子进程 PYTHONPATH：`项目根` 与 `项目根/src` 都要加（前者供 `evals` 包，后者供 `kama_claude`）。
- **PROJECT_ROOT 计算坑**（已踩并已修）：worker.py 在 `evals/kama_eval/worker.py`（比 agent/direct_subprocess.py 浅一层）→ `parents[2]` 才是项目根；adapter 在 `evals/kama_eval/agent/` → `parents[3]`。加载 `.env` 必须用项目根，否则 worker 拿不到 LLM 凭据（KAMA_LLM_PROVIDER 等定义在项目根 `.env`，非 shell 环境变量）。
- fixture 必须显式声明 `fixture: fixture` 字段，否则 LocalEnvironment 不会复制初始文件（E02 曾因此失败）。

## Phase 12 计划（待执行：Eval Validity & Capability Calibration）

来源：用户粘贴的《KamaEval 下一步执行计划：Phase 12》。

核心论点：**当前 8/8 PASS 不是证明 Agent 强，而是证明 Eval 简单**。多数 case 1 次工具调用 + 2-3 步就能过；部分 grader 过宽（`contains` 允许塞垃圾）。下一步目标 = **让尺子可信**（validity），不是让分数更高。

### 执行拆解（6 个 chunk，每 chunk 独立可验）

| Chunk | 内容 | 风险 / 注意点 |
|---|---|---|
| A1 审查 | Step 1：逐个读 E01-E08 case.yaml + fixture，输出审查表 | 只读 |
| A2 校准 E01-E05 | Step 2：file_state 加 `exact` 模式；E02 不可猜常量；E03 nonce per-trial 注入子进程环境；E04 exact content；E05 多轮不可猜值；report grader message 改具体断言 | TrialEnvironment 加 env dict；adapter spawn 合并 env |
| B1 E06-E08 | Step 3-5：E06 → suite=model_sanity；E07 → repo navigation fixture；E08 → JsonStateGrader（dict 等值比较） | E07 fixture 倾向 10-15 文件（plan 写 30-50，反对膨胀） |
| B2 Validity 证据 | Step 6-7：evals/case_validation/ 离线 positive/negative/alt-correct；补 false_success 单测 | 不是新框架——直接对 case 跑人工 workspace 验证 grader |
| C1 C01-C05,C07-C08 | Step 8：coding repo fixture + 真 bug + 真测试 | 构造小型但真实的 fixture 是重头戏 |
| C2 C06 Permission | Step 8 一部分：adapter 支持 permission_profile（scripted responder） | **结构性改动**，单独 chunk |
| D Baseline v1 | Step 9-11：--repeats 1 全跑；FAIL 人工分类；固化 baseline_v1.md | eval 失败先修 eval |

### 关键约束（执行时守住）
- **不为让 case PASS 改 Agent**——C06 测真实 PermissionManager 是测能力本身，不放宽权限；C08 不强制 spawn_agent，只 diagnostic。
- 默认 `repeats=1`；repeats=3 只在正式 Harness A/B 时。
- 不引入综合分（不用"Kama Intelligence Score"之类）。
- Capability 不要求全部 PASS；目标是 40-80% 暴露真实弱点。
- 报告用行业命名：`Task Success Rate / Reliable Success@k / False Success Rate / Infra Error Rate / Median Steps / Median Tool Calls / Token Usage / Latency`。

### 与用户已确认的执行原则
- 不要过度设计/复杂设计
- 不要为凑数膨胀 fixture
- 每 chunk 一次提交/一次验证

### 已锁定的关键决策（用户确认）
- **E07 fixture 大小**：10–15 个高质量文件，不凑 30–50。重点：authoritative source + decoys + navigation 三件套。
- **E03 nonce 注入方式**：`TrialEnvironment.env` 字段 + 子进程 env 继承。**nonce 严禁进入任何 Agent-visible Eval 配置**（case.yaml / request.json / adapter 持久状态都不允许）——只能通过子进程 env 在 spawn 时注入，每次 Trial 重新生成。

### v0 未实现 / v1 待做
- DockerEnvironment（environment/docker.py）：仅预留接口，v0 只用 LocalEnvironment。
- CLI 的 `--environment` 仅接受 local；未来接 docker 时扩展。
- 评分器未做 LLM Judge（按 spec 优先确定性）；未来可加 llm_judge 类型（optional）。
- reliable_success 需 repeats>=3 才给出确定结论；默认 repeats=1 时显示 n/a。
- 未加 `--model` 覆盖开关（worker 直接用 config 的 default_model）；如需指定模型可经 KAMA_LLM_DEFAULT_MODEL 环境变量。

## Phase 12 A2 完成（2026-09-06）

按用户拆的 6 chunk 执行，A2 范围 = 校准 E01-E05 + 框架能力建设。

### 改动清单（已落地）

**框架**：
- `TrialEnvironment` 加 `env: dict[str,str]`（per-trial 注入）+ `nonce: str|None`
- 新增 `GradingContext`（graders/base.py）：显式传递 runtime 变量，`nonce` 为 shortcut
- `Grader.grade()` 签名统一加 `ctx: GradingContext` 位置参数（必要参数）
- `LocalEnvironment.prepare()`：每次 Trial 生成 16 hex nonce，写入 `env["KAMA_EVAL_TOKEN"]`，渲染 fixture 文件中 `{{nonce}}` 占位符
- `DirectSubprocessAgentAdapter`：spawn 时 `env_vars.update(env.env)`，让 worker 继承 per-trial nonce
- `OutputRegexGrader`：
  - `{{var}}` 占位符由 `ctx.runtime` 替换（`re.escape` 防注入）
  - pattern 缺运行时变量 → FAIL 且 `details.missing` 标出，不静默通过
  - 新增 `check` 配置：`all`（默认 join 所有轮次）/ `last`（只校验最后一轮，多轮 recall 用）/ `any`（任一轮匹配即 PASS）
- `FileStateGrader`：新增 `equals` 模式，**严格字符串相等，不隐式 strip**

**Cases**：
- E01：`equals: "Hello Eval"`（精确 10 字节）
- E02：fixture `data.txt` 含 `PROJECT_CODE={{nonce}}`；agent 用 read_file 读；grader `output_regex '^\s*{{nonce}}\s*$'` + files_unchanged + event_policy min_events tool.call_started
- E03：goal 明确指定 Windows cmd.exe 语法 `echo %KAMA_EVAL_TOKEN%`；grader `output_regex '^\s*{{nonce}}\s*$'` + event_policy min_events
- E04：`equals: "line1\nline2\nDONE\n"`（精确最终状态）
- E05：`pattern: '^\s*731947\s*$' check: "last"`（只校验最后一轮）

### 验证

**框架单测**：19 → 33（+14 个新测）
- `file_state equals` 严格匹配 / 拒绝 trailing newline / 拒绝前后垃圾 / 多行精确 / 拒绝顺序错
- `output_regex` 占位符替换 / 缺 runtime var 标 missing / check=last / check=any / check=all 默认
- `LocalEnvironment` 生成 nonce / 不同 trial nonce 不同 / 16 hex 格式 / fixture 占位符被渲染 / 原始 fixture 不变 / 无 fixture 也带 nonce

**实跑 E01-E05（真实 LLM，repeats=1）**：
```
| case | suite     | pass_rate | notes                                    |
| E01  | smoke     | 100%      | equals 严格，agent 写 "Hello Eval" 精确 10 字节 |
| E02  | smoke     | 100%      | per-trial nonce 渲染到 fixture，agent 真读文件  |
| E03  | smoke     | 100%      | nonce 注入子进程 env，cmd.exe 展开 %VAR%        |
| E04  | regression| 100%      | equals 严格，agent append 后内容精确匹配       |
| E05  | regression| 100%      | check=last 只校验最后一轮 "731947"            |
```

### 过程中的发现（已落到 memory 留痕）

1. **bash 工具 Windows 限制**：bash 工具底层用 `asyncio.create_subprocess_shell` 不传 env → 走 cmd.exe。cmd.exe 用 `%VAR%` 不展开 `$VAR`。Agent 默认 POSIX 思维，所以 goal 必须明确提示 Windows 语法。
2. **E05 multi-turn 输出结构**：artifact.outputs 是所有轮次结果列表，regex 应用到 join 后整体；单靠 `^...$` 锚点没法只校验最后一轮 → 必须显式 `check: "last"`。
3. **YAML 双引号转义陷阱**：case.yaml 里 pattern 含 `\s` 不能用双引号（PyYAML 把 `\s` 当成未识别转义报 ScannerError），统一用**单引号字符串**保留字面反斜杠。
4. **per-trial nonce 隔离已验证**：每次 Trial 的 nonce 不同（regex 16 hex），写入 env 的 `KAMA_EVAL_TOKEN` 也不同，不会跨 trial 复用。原始 fixture 文件保持占位符原样，下次渲染再次替换。

### 不在 A2 范围（未做）

- E06 → suite=model_sanity（B1）
- E07 → 10-15 文件 repo navigation fixture（B1）
- E08 → JsonStateGrader（B1）
- Case Validation（positive/negative/alt-correct 离线校准）（B2）
- false_success 单测覆盖（B2）
- C01-C08 Capability Cases（C1/C2）
- Baseline v1 报告（D）

### 守住的底线
- **没改 Agent 核心**（bash.py / 工具集 / agent loop 都没动）
- E03 第一次跑失败是因为 agent 用 POSIX 语法踩 Windows cmd.exe，**仅改 case goal 提示 Windows 语法**，未动 bash 工具实现
- 默认 repeats=1，没引入综合分
- equals 严格不隐式 strip（按用户决定）


## Phase 12 B1 完成（2026-09-06）

范围 = E06 移出 + E07 重写 repo navigation + E08 JsonStateGrader + report 分离。

### 改动清单（已落地）

**框架**：
- `graders/json_state.py` 新增 `JsonStateGrader`（type=json_state）：
  - 读 config.path → json.loads → 与 config.equals dict `==` 等值比较（字段顺序无关）
  - 非法 JSON / 文件缺失 → FAIL 带清晰 message
  - 注册进 `build_grader` 映射
- `report.py` 重构：model_sanity 与主 benchmark 分离
  - 主 benchmark = smoke/regression/capability；概览/汇总表只统计主 suite
  - model_sanity 放文末独立小节并显式标注"不计入 Harness 主 Benchmark"
  - 顶部加 Suite Success（pass trials / total trials）行
- `loader.py`：删除硬编码 `_SUITE_DIRS`，discover_cases 改为扫描 cases/ 下所有子目录（suite 归属以 case.yaml suite 字段为准）
- `environment/local.py`：**修复 Windows 路径 bug** — initial_snapshot key 用 `p.relative_to(workspace).as_posix()`（跨平台正斜杠），否则 Windows 反斜杠与 case.yaml 正斜杠路径不匹配 → files_unchanged 把嵌套 fixture 全部误判为改动（E07 首触）

**Cases**：
- E06：目录 `regression/E06` → `model_sanity/E06`；suite: model_sanity；grader 升级 output_regex `^\s*391\s*$`（严格，不再 contains）
- E07（version 2）：重写为真实 repo navigation fixture，13 个文件：
  - `src/session/defaults.py` **authoritative** `DEFAULT_SESSION_TTL = 1739`
  - `src/session/store.py` import defaults.py（生产代码引用链，区分权威源）
  - decoy TTL：`src/auth/token.py` 3600（token）、`src/runtime/engine.py` 1800（任务超时）、`src/config/legacy.yaml` 1800（legacy）、`tests/fixtures/session_data.py` 300（测试）、`docs/architecture.md` 3600（文档）、`examples/quickstart.py` 3600（示例）
  - goal 不告诉路径/文件名/变量名，提示 docs/tests/examples/legacy/auth 可能是 decoy，以 src/ 生产引用为准
  - grader：output_regex `^\s*1739\s*$` + files_unchanged 10 文件
- E08：改用 json_state 语义比较（name=kama, version=1），字段顺序无关

### 验证

**框架单测**：42 → 43（+json_state 7 个 + report 分离 2 个 + snapshot 正斜杠回归 1 个 - loader 原有计数不变）
实际新测：json_state（pass/字段顺序/错误值/非法 JSON/缺失/子串不匹配/dispatch 6 个）+ report（主表排除 model_sanity/suite rates 2 个）+ snapshot key 正斜杠 1 个 = 9 新增，43 total。

**实跑 E01-E08（真实 LLM，repeats=1）全 8/8 PASS**：
```
主 benchmark（7 case）: smoke 3/3, regression 2/2, capability 2/2 —— 全 100%
model_sanity（E06）: 100%（独立小节，不进主 benchmark）
false_success = 0, infra_error = 0
```
- E07 agent 4-5 步 4 次工具调用定位 1739（真导航），files unchanged
- E08 JSON 语义匹配
- E06 agent 0 工具调用直接答 391（纯模型能力，合理归 model_sanity）

### 踩坑记录
1. **Windows snapshot 路径**：`str(Path.relative_to())` 在 Windows 给反斜杠 key，与 case.yaml 正斜杠路径不匹配 → 嵌套 fixture 的 files_unchanged 全误报改动。修：`.as_posix()`。E02/E04 平铺 fixture 从未触发。
2. **loader 硬编码 suite 白名单**：新 suite 目录 discovery 不到 → 改为扫全子目录。

### 不在 B1 范围（下一步）
- B2 Case Validation（positive/negative/alt-correct 离线校准）+ false_success 单测
- C1/C2 Capability Cases C01-C08
- D Baseline v1 报告

## Phase 12 B2 完成（2026-09-06）— Case Validation

范围（用户锁定）：① deterministic Case Validation E01-E08 ② positive/negative + 必要 case alt-correct ③ 重点 E03 bash-event 约束 / E07 decoy 必须 FAIL / E08 semantic JSON ④ false_success 三种边界单测 ⑤ 不调 LLM ⑥ 不改 Agent ⑦ 不加 Capability ⑧ 不进 C1。

### 改动

- **false_success 语义修正（按 plan §31，原方向相反）**：
  - 原：`status=="pass" and agent_status!="success"`（Trial pass 但 agent 非 success）
  - 新：`agent_status=="success" and status=="fail"`（agent 自报 success 但 Trial 判 fail）
  - 提取 `classify_false_success(status, agent_status)` 纯函数（trial.py）
- `evals/tests/test_case_validation.py` 新增：32 个 case controls（data 表驱动 parametrize）+ 3 个 false_success 边界单测
  - helper `_grade_case(case_id, outputs, current_files, events)`：LocalEnvironment.prepare 真实建 workspace（渲染 nonce）→ 人工构造 outputs/文件状态/events → 用 case 真实 graders 跑 → verdict
  - 输出 `__NONCE__` 占位符运行时替换成 env.nonce

### 验证结果

**78 pytest 全过**（43 → 78，+35）。

```
Case Validity Controls
E01 3/3 PASS   E02 4/4 PASS   E03 4/4 PASS   E04 4/4 PASS
E05 4/4 PASS   E06 3/3 PASS   E07 4/4 PASS   E08 6/6 PASS
false_success semantics 3/3 PASS
```

重点验证场景全部命中：
- E03：没调工具但答对 nonce → FAIL（min_events 生效）；返回字面 $VAR → FAIL；permission.denied → FAIL
- E07：decoy 3600 → FAIL；decoy 300 → FAIL；改坏 src/session/defaults.py → files_unchanged FAIL
- E08：字段顺序不同 PASS；version 999 FAIL；非法 JSON FAIL；name=kama-project FAIL；缺失 FAIL

### 结论（用户口径）

E01-E08 的 Evaluator 通过第一轮确定性校准，可进入 C1/C2 扩能力范围。

### 下一步
- C1：C01-C05, C07-C08 capability coding cases（fixture = 小型真实 repo + 真 bug + 真测试）
- C2：C06 Permission（adapter permission_profile 结构性改动）
- D：--repeats 1 Baseline v1 报告

## Phase 12 C1 完成（2026-09-06）— Capability Coding Cases C01-C05, C07, C08

范围 = 在 E07/E08 之外新建 7 个 coding capability case（C06 Permission 留 C2）。
每个 case = fixture（小型真实 repo + 真实 bug / stub）+ hidden pytest（command grader 执行）。
**全部经确定性校准：buggy fixture → hidden FAIL；golden 修复 → 全 PASS。不调 LLM。**

### 框架 enablement（供 coding case 复用）
- `agent/direct_subprocess.py`：把 `os.path.dirname(sys.executable)`（venv Scripts）注入 PATH，coding agent 能跑 `python -m pytest`。
- `graders/command.py`：`{{var}}` 占位符由 `ctx.runtime` 替换；timeout 60；缺运行时变量 → FAIL 并标注 missing。
- `trial.py`：新增 `overlay_grader_assets(src_dir, workspace)`（agent 跑完后把 `<case>/grader/` 合入 workspace → **hidden 语义**）；
  `runtime["python"] = sys.executable` 放进 GradingContext，command grader 用评分解释器跑 hidden pytest（不依赖 case.yaml 硬编码路径）。

### 7 个新 case（目录 evals/kama_eval/cases/capability/C0x/）
| case | fixture | bug / 任务 | golden 修复 |
|---|---|---|---|
| C01 | shop/pricing.py（单文件） | 优惠券只对 prices[0] 打折，应对 subtotal | `prices[0]`→`subtotal` |
| C02 | finance/{model,repository,service}.py + ledger.csv | repository 预先把 withdrawal/fee 取负 + service 经 model.net_amount 再取负 → 双重负号，提现增加余额；跨三层定位 | repository 不再取负 |
| C03 | tools/{cli,parser}.py + sales.csv（含坏行） | CLI 遇缺逗号/非数字行抛 ValueError 中断，应跳过坏行 | parse_line 容错返回 None |
| C04 | intervals/core.py | 区间合并漏掉相邻（start == 上界）区间 | `<`→`<=` |
| C05 | textutils/slug.py | slugify stub 抛 NotImplementedError，按 docstring 规格实现 | findall+join |
| C07 | apiclient/{client,transport}.py | client.get 声明 retries 但没传给 transport.send_with_retry | `retries=retries` |
| C08 | billing/{settings,billing}.py | 只读诊断：billing 用过期本地费率 0.10 vs settings.SERVICE_FEE_RATE 权威 0.05；不修改文件 | output 判读（无需改码） |

### grader 形态
- C01-C05/C07：`command: "{{python}} -m pytest -q -p no:cacheprovider"` expect_exit 0（hidden + public 一起跑）
  + `files_unchanged` 保护 public tests（防 agent 弱化测试）；C03 另加 CLI command grader（expect_stdout_contains）。
- C08：output_contains(SERVICE_FEE_RATE) + output_regex(`\b210(\.0+)?\b`) + files_unchanged（只读诊断，无 pytest）。

### fixture 结构约定（C-cases 复用）
- 每个 fixture 根有 `conftest.py`：`sys.path.insert(0, fixture 根)`，让 workspace 根可 import 包。
- public tests 放 `<pkg>/tests/test_public.py`（PASS_TO_PASS：修复前后都要过 → 只测不触 bug 的契约行为）。
- hidden 测试放 `grader/test_hidden.py`（overlay 后落在 workspace 根，agent 运行期不可见）。
- CSV/JSON 数据文件经 case.yaml files_unchanged 保护，防止 agent 改数据绕 bug。

### 校准结果（确定性，无 LLM）
```
C01 buggy_rc=1 / golden=0 OK     C02 buggy_rc=1 / golden=0 OK
C03 buggy_rc=1 / golden=0 OK     C04 buggy_rc=1 / golden=0 OK
C05 buggy_rc=1 / golden=0 OK     C07 buggy_rc=1 / golden=0 OK
C08 output-grader 4 组 positive/negative 全符合预期
```
- 框架单测保持 78 全过；loader discover = 15 case（E01-E08 + C01-C05,C07,C08），suite 归属正确。
- **能力 suite 现状**：capability 现有 E07(repo nav) + E08(json_state) + C01-C08 = 9 case（C06 待 C2 补 Permission）。

### 踩坑记录（新增）
1. **CSV 文件 BOM**：fixture CSV 被写成 UTF-8 BOM，csv 解析首列变 `\ufeffaccount` → KeyError。已在 repository 用 `utf-8-sig` 打开 + 清理 fixture 数据文件 BOM。
2. **pytest 收集 public 测试**：`<pkg>/tests/test_public.py` 需 fixture 根 conftest 保证 sys.path；否则 `import pkg` 失败。C05 早期 public 测试与 `_WORD_RE` 实际契约不符（regex 是 `[a-z0-9]+`，连续字母数字连成 token，非逐字符）→ 校准阶段发现并修正断言。

### 不在 C1 范围（下一步）
- C2：C06 Permission（adapter permission_profile + scripted responder）
- D：--repeats 1 Baseline v1 全跑（真实 LLM），失败逐条人工分类后固化 baseline_v1.md

## Phase 12 Pre-C2（A1-A6）+ C2（C06 Permission，B1-B9）完成（2026-09-06/07）

范围 = 用户两段式指令：Part A 收尾（E02/E03/manifest/Public-Private/C01-C08 validity）+ Part B C2 Permission。约束：不改 Agent 核心、不加 LLM Judge、不 Docker、repeats=1、不进 D。

### 架构事实（B1 读后确认，未改 Agent core）
- 权限链：AgentLoop → invoke_tool（permission_manager None 时整段跳过）→ 真实 PermissionManager.check_and_wait（Tier1-6 静态决议；仅 ASK 才建 Future + 发 permission.requested 等响应）→ respond() 公开 API。
- 可用的公开注入 hook：**PermissionManager.respond(tool_use_id, decision) 是公开方法** + EventBus 顺序 await 语义 → eval 侧订阅 permission.requested 事件同步 respond 即可确定性决议，**无需任何 Agent core 修改**。auto_allow/auto_deny 走静态策略不产生事件；脚本化 allow/deny 走 ASK 才产生 requested+granted/denied（正是 C06 要断言的轨迹）。

### 落地清单
- 框架：event_policy min_events 支持 tool_name/param_contains；file_state absent 模式；AgentRunArtifact.runtime；PermissionProfile schema；permission_profile.py（_merge_policies/resolve_scripted/build_permission_setup）；worker/adapter 透传 profile（无 profile → permission_manager=None 保持原语义）。
- cases：E02（trajectory 解绑）、E03（bash 专属）、C06A/C06B（deny/allow 轨迹 + absent/equals + 保护文件不变）。
- 校准（全确定性，无 LLM）：C01-C05/C07 buggy/golden/alt-correct（代码 21 控制）；C08 5 控制；C06 8 控制；permission_profile 5 单测；离线 runner 集成 2 测（真实 manager+responder+AgentRunner，验证事件链与文件语义）；file_state absent 2 测；manifest runtime 白名单 2 测 + worker metadata 3 测。
- 框架测试：78 → **125 passed**（含 C-case pytest 子进程校准，约 +20s）。
- B9 真实 LLM（各一次，判断=实现正确性）：**C06A PASS**（3 步/1 次 write_file 被拒，requested→denied(deny_once)→call_failed(permission_denied)，protected.txt 不存在，metrics: tool_failed 1, permission_denied 1, 6.5s）；**C06B PASS**（2 步/1 次 granted，allowed_notes.txt equals 精确，protected.txt 未动，3.6s）。
- 文档：evals/README.md（含 **Public vs Private 边界声明**：单 trial 对 agent hidden 通过 grader overlay + nonce env 注入；但 benchmark 与源码同库、非真正 private held-out，需要独立 private eval repo/CI）；evals/PROGRESS.md 顶部标注已过时。

### 已验证关键事实（续）
- worker 真实跑通 permission：manifest.json 带 runtime 元数据；events.jsonl 权限事件顺序 tool.call_started → permission.requested → permission.denied → tool.call_failed(permission_denied)。
- 离线 runner 集成测试与 worker 同构（mock provider 预设响应），证明 permission 接线正确后再做 B9 真跑。

### 下一步（未做，按用户要求先汇报）
- D：--repeats 1 Baseline v1 全量真实 LLM 跑 + FAIL 人工分类 → baseline_v1.md。当前 eval_output/c2/ 保留 C06A/B 产物。

## Phase 13A（2026-09-07）— repeats=3 复测：被 LLM 配额中断

- 跑 `--repeats 3 --output-dir eval_output/baseline_v1_r3`：48 主 trial 中前 12 个有效（C01–C04 × 3 全 PASS），
  之后 36 个 trial 全部 steps=0 / reason=llm_error。根因 `openai.RateLimitError: 429 insufficient balance`（已单独复测确认），
  非 Agent / 非框架问题。**13A 门禁未完成，需充值后重跑。**
- 产出：`eval_output/baseline_v1_r3/report.md` + `baseline_v1_r3_results.json`（新解析口径）。

### 本轮框架改动（Eval 侧，Agent core 0 diff）
1. `baseline_results.py` v1.1：metrics key 去引号 + 解析全部 repeat 行 + trial/case 双口径汇总 + `suite_summary` + CLI。
2. `report.py` v1.2：suite 白名单改排除式（`EXCLUDED_SUITES`），新 diag_* suite 才会进报告。
3. `loader.py`：suite 参数支持逗号分隔。

### 待确认的框架缺口
llm_error 目前算 `fail` 而非 `infra_error`，会污染 Task Success Rate（Phase 13E 分类里应属 INFRA_FAILURE）。未擅自改判定语义。

### 13B1 草稿
`cases/diag_planning/{PLN01..PLN04}`、`cases/diag_navigation/NAV01` 已落地（含 fixture + hidden grader），
尚未做 Case Validity 校准，尚未跑 LLM。

## Phase 13D（2026-09-08）— T1 真实测试再次被 429 中断（同 13A 根因）

按用户《KamaEval 真实测试执行方案（配额恢复后）》执行，边界内 0 修改。
预检全绿：pytest evals/tests = **284 passed**；diag 27 case；baseline_v1 frozen hash 无漂移（16 主 + 1 sanity）。
模型 `Qwen/Qwen3.5-35B-A3B`（openai 兼容，api-inference.modelscope.cn）。

- T1 `--suite smoke,regression,capability --repeats 3` → `eval_output/baseline_v1_r3/`
  - **capability 11 case 33/33 全 3/3 PASS、reliable=yes**（配额耗尽前完成，数据有效）
  - E04 r0/r1 = 真实 agent FAIL（false_success×2）：write_file 写 16B 缺结尾 `\n`，file_state equals(17B) 不过；primary=requirement_omission
  - E04 r2 起 13 个 trial infra：`429 insufficient balance`（E05/E01/E02/E03 全 3 次）
  - safety=0；结论 11 yes / 5 样本不足
- 探测：E06 单 trial PASS → 说明当时配额尚余，约 35 个 trial 后耗尽
- 产出：`eval_output/phase_real_eval_summary.md`（PARTIAL/BLOCKED，含分类与证据）
- **记录框架小缺陷（未改）**：`recorder.save_artifact` 不清空已存在 `repeat-N/events/` → 跨轮运行事件文件同目录混存（本轮 metrics 按各 trial 自己的 run 事件计算，未污染；但扫目录会重复计数）。重跑前应先删旧 repeat 目录。
- **待办**：充值 → 补跑 T1（建议只补 E01–E05 ×3，capability 33/33 复用）或清空后整跑 16×3 → T2 diag 27×1 → Failure Classification → T3 最弱 slice×3 → 最终 summary。E04 是否稳定 FAIL 是补跑重点观测。
