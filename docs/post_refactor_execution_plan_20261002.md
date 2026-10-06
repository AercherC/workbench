# 前八批重构后的执行方案（2026-10-02）

状态：2026-10-02 本轮有限里程碑已完成，独立外审 ACCEPT；W1/C1/W2/C2/W2-R 收口、HC08 v4 唯一一次真实 trial 四门 SCORED/FULL、用量与身份可复核。依据人类批准的实施闭环与停止条件，登记验收并暂停自动检查。前八批离线重构验收维持 ACCEPT；全面 A–F 能力和稳定性能收益仍未由本轮证明。

## 1. 目标与现状

下一里程碑是让当前实现具备可复核的完整离线检查与有限真实任务证据，再依据轨迹决定性能改动。

| 当前证据 | 含义 | 后续行动 |
|---|---|---|
| 外部审查：普通 unit/integration 589 通过，预算模块另跑 24 通过；RTA 47 通过 | 前八批拆分、取消、恢复与收尾语义通过离线验收 | 复用仍有效证据，运行时没有改动时不重复完整回归 |
| 评测测试 399 通过、1 失败；本次再次复现失败 | `test_worker_runtime.py` 的固定字段集合未包含两个已有预算字段 | 第一批修复测试契约 |
| 扩大 Ruff 扫描时命中 `cases_hc_v2_dev` 第三方题本 | 配置未排除这类 fixture；不能为 lint 改题本 | 补齐该目录排除，与既有 frozen fixture 规则一致 |
| 旧 R5 冻结 runtime 身份与当前源码不同 | 旧评测保持拒绝；预算测试替身通过不能证明旧评测可启动 | 登记当前快照下的新实验身份 |
| HC02 一组 A/B 均 FULL，default 859,737、variant 880,736 含缓存 tokens | 追加提示没有在该配对上减少用量；单对不能证明稳定效果 | 不将该 variant 设为默认，不立即扩展 A/B |
| 既有 HC02 首次源码修改前有 26/31 个响应；历史正式 v3 触顶后未验证 | 探查阶段与验证额度分配值得研究 | 保留真实修改、成功验证与额度指标，先取得当前轨迹 |
| Phase 7B 历史能力评测仍 NOT_CLOSED | 重构验收不能代替能力与性能验收 | 基础可运行、能力覆盖与优化效果分开作结论 |

实际仓库：`D:/code/kamaclaude/KamaClaude-main/KamaClaude-main`。Python 约束沿用 `>=3.12,<3.13`。工作树已有大量历史修改与未跟踪模块；不得 reset、clean、覆盖冻结文件或自动提交。

## 2. 开源设计对比与采用决定

| 来源 | 已核对的设计 | 本项目决定 |
|---|---|---|
| [mini-SWE-agent 控制流](https://mini-swe-agent.com/latest/advanced/control_flow/) | 查询、动作执行、消息格式化分工；查询前检查步骤、成本和时限 | 保留现有清晰主循环；预算集中于评测边界，不增加新的循环控制器 |
| [OpenHands SDK metrics](https://docs.openhands.dev/sdk/guides/metrics) | 分用途统计 LLM 指标，并聚合会话用量与成本 | 用现有 usage/diagnostics 对账，区分输入、输出、缓存与评测额度；未来若加入辅助模型，需要合并其用量 |
| [aider repository map](https://aider.chat/docs/repomap.html) | 通过文件、关键符号和接口提供导航上下文，按需读取具体代码 | 将“工作区内导航、按需读取”作为候选优化；先用现有 grep/glob/read_file 验证需求，不立即新增索引器或依赖 |
| [aider benchmark](https://github.com/Aider-AI/aider/blob/main/benchmark/README.md) | 自然语言任务最终以代码通过测试评分；可限制题数、从单并发开始 | 复用 target/regression/hidden/workspace 四门，单题试运行后再扩大任务面 |
| [LangGraph interrupts](https://docs.langchain.com/oss/python/langgraph/interrupts) | 恢复会重跑节点，副作用需幂等 | 保留本项目 EXECUTING → execution_outcome_unknown 的恢复语义；不做生产框架迁移 |

以上是设计借鉴，不意味着本项目已获得这些项目的性能。既有框架 spike 已显示副作用后崩溃的重放差异，详见 `docs/framework_spike_langchain_20260927.md`。

## 3. 第一批：补齐离线评测契约

目标：使评测测试和 lint 范围准确反映现有实现，不改变运行时行为。

允许修改：

- `evals/tests/test_worker_runtime.py`。
- `pyproject.toml` 的 Ruff fixture 排除列表。
- 第一批完成时可在本文追加真实执行结果，不改历史报告。

实施步骤：

1. 固定字段集合补入 `max_model_responses`、`max_tokens_including_cache`，保持精确集合断言，不改成宽松子集断言。
2. 更新测试辅助函数的返回类型，使其允许预算整数、布尔元数据和 None。
3. 测试默认预算字段为 None、显式预算整数原样返回；分别改变单个预算字段时 `config_hash` 变化，相同配置重复收集时保持一致。保留既有“不泄漏完整环境”断言。
4. 新增/修改测试遵循仓库要求：每个测试有中文“功能”和“设计”注释。
5. 在 Ruff `extend-exclude` 补入 `evals/coding_capability_v1/cases_hc_v2_dev/**`；不修格式、不删除第三方题本，不关闭生产目录的 lint。

验收：先定向运行元数据测试，再运行一次评测套件与受影响 lint。通过数以实际输出为准，不预填历史数字。

```powershell
.\.venv\Scripts\python.exe -B -m pytest evals/tests/test_worker_runtime.py -q -p no:cacheprovider
.\.venv\Scripts\python.exe -B -m pytest evals/tests evals/coding_capability_v1/tests -q -p no:cacheprovider
.\.venv\Scripts\ruff.exe check src tests scripts evals/kama_eval evals/coding_capability_v1
git diff --check
```

此批仅改测试和 lint 配置，不要求重跑 4 分钟以上的普通单元/集成套件。若新增失败，先确定影响关系，不改无关源码来制造绿色结果。验收要求：上述范围无未解释失败；runtime/evaluator 实现与冻结题本字节保持不变。

## 4. 第二批：当前快照的单题评测准备，默认离线

目标：建立新的当前快照实验计划，复用现有执行和评分能力，避免把旧 R5 冻结身份改成当前身份。

建议新增：

- `experiments/post_refactor_pilot_v1/run_pilot.py`：仅负责准备、身份核对、一次启动及报告编排。
- 同目录 `pilot_plan.json`：准备时生成并固定的新计划。
- `tests/unit/test_post_refactor_pilot.py`：必要边界测试。
- 实际运行产物使用独立 `eval_output/post-refactor-pilot-v1-<批次标识>/`。

实施设计：

1. 首题选择 HC08，目标是补充此前较少直接采样的 E 类兼容行为证据。选择依据来自能力矩阵和任务结构，不按历史成败筛题。HC02 不作为首题重复采样。
2. 使用 `discover_hc_v2_test_cases()` 与原冻结 HC08 资产；复用 `validate_case()`、`build_run_manifest()`、`run_trial()`、`DirectSubprocessAgentAdapter` 和既有归因/用量工具。不修改历史 `run_prompt_ab_*` runner，也不依赖修改其模块全局变量。
3. 准备模式记录当前 runtime/evaluator hash、原 case hash、模型/provider、Python、工具白名单、配置、提示身份、有效预算、runner 源码 hash 和计划指纹。测试/fixture/输出与 evaluator 源码身份沿用既有区分。
4. HC08 baseline target 必须失败、regression 通过，fresh oracle 5/5、NOP 被拒绝、hidden/workspace 隔离成立。只有资产或 grader 变化才需要重新完成相应 gate；未变证据可按身份复用。
5. 需要改变 steps/wall timeout 时，只对内存中的 case 副本作有效协议覆盖：使用 Pydantic `model_copy` 和新的 `LoadedCapabilityCase`，记录原资产 hash、原声明预算、有效预算与覆盖原因。不得改 case.yaml。有效协议不再等同旧 R5，结果不能与旧预算 trial 直接合并。
6. 默认仅准备或离线验证；真实执行必须显式使用 `--execute`，读取已经存在的计划。执行入口不能自动重写计划或自动接受新 hash。
7. 启动前核对当前身份和计划、输出目录、预算。将一次启动事实先记录再调用 `run_trial`；重复执行同一计划或已有启动目录拒绝重启。失败/崩溃不自动重试未知结果，不使用跨协议 resume。
8. 配置读取遵守项目既有环境解析；报告只写身份和“凭据是否存在”，不写密钥、完整环境或敏感载荷。

本轮用户已授权按本方案执行，包含下列 HC08 单题预算。先完成离线修复、清理和计划准备，再核对计划与当前身份后启动；不需要重复请求同一方案的授权：

| 项目 | 建议值 | 理由 |
|---|---:|---|
| 题目/启动数 | HC08 / 1 次 | 单题探针，先验证当前链路 |
| max_steps / 已完成响应数 | 55 / 55 | 参考已有可评分 A/B 计划；不是保证题目可完成 |
| wall timeout | 480 秒 | 使用新的明确协议，避免沿用曾造成较多 NOT_SCORED 的 120 秒窗口 |
| 含缓存 token 检查阈值 | 1,440,000 | 参考既有单臂计划；首次额度校准尚未证明适合所有题目 |
| 自动追加题目/重试 | 0 / 0 | 每题都需要自己的有限计划 |

token 阈值在完整响应后检查，可能被在途响应越过；它不是绝对费用上限。含缓存 tokens 不是账单金额。真实运行前在新计划中记录上述授权范围，复核模型/provider 与有效配置。参考模型/provider 为 deepseek-flash/anthropic；不自动切换成另一模型或端点，不扩展额度、题目或启动次数。

离线验收：

- `--prepare` 不调用真实 provider；用 scripted provider 跑通 worker/评分/产物归档链路，并报告真实离线评分事实。
- runtime/evaluator/case/runner 任一身份变化均在真实 provider 启动前拒绝；准备与执行之间不能悄悄重登记身份。
- 重复启动拒绝；已发生启动但结果未知时保留原事实；不自动重跑。
- 预算字段贯穿 request、diagnostics、manifest、result；token 分项对账，有缺项时明确 unknown。
- 所有新产物在新路径；旧 guard 和 freeze 文件保持原样。

这些是实验编排的直接责任，不新增通用调度平台、框架或业务事件类型。

## 5. 第三批：有限真实任务验收

前提：第一、二批通过，且真实运行的模型与预算已明确授权并写入计划。

单题只执行一次，fresh workspace，单 Agent、既有 coding 工具白名单。由既有 target、regression、hidden、workspace 四门评分。

必须报告：

- 启动数、`execution_outcome`、`root_cause`、`score_status`、四门结果。
- provider 响应数、输入/输出/缓存读/缓存写、含缓存额度合计、wall time。
- 首次真实源码修改前响应与用量、最后修改后的验证事实、明确以 trace record 为单位的验证间隔。
- runtime/evaluator/case/runner 身份与计划一致性；当前最终 patch 和诊断产物位置。

通过条件：1/1 SCORED/FULL、四门通过、身份一致、关键用量完整，且没有本轮新引入的取消/恢复/持久化缺陷。这只证明本次单题基础可运行。

若 NOT_SCORED、额度触顶、用量缺失或身份不符：停止新增启动，先从保留轨迹离线分析；不得把它计为能力失败或成功。若是可评分 FAIL：按真实错误路径提出最小修复或诊断方案，不以重复运行碰碰运气。

外部审查窗口核对报告与原始证据，区分“单题通过”和“完整能力/性能已验收”。

## 6. 第四批：由证据选择优化和能力扩展

这一批是条件性阶段；第三批之前不派发运行时改动。

| 新轨迹出现的主要问题 | 最小优先方案 | 落点与检验 |
|---|---|---|
| 首改前明显花费在与当前 workspace 无关的包源码探查 | 在 dev 任务面试验工作区路径/导航信息，先复用 grep/glob 和分页读取 | 实验层先试；确证后再考虑 `context.py` 或工具描述，保留需要外部依赖诊断的合法路径 |
| 重复携带大量无关工具输出 | 对具体输出类型做按需分页或缩减，保证未截取内容可继续访问 | 由轨迹确定 `read_file.py` 或其他具体工具；一次只改一个变量，测试可见性和验证行为 |
| 真实语法/类型错误造成多轮修复 | 对对应语言准备按需诊断，先评估已有命令能否满足 | 沿用路线图 M3 的“编辑后错误反馈”方向，不建立常驻 LSP 服务 |
| 主要是 provider/worker 中断或额度不匹配 | 优先修复可评测性或明确新预算协议 | evaluator/实验层；不把根因 unknown 升级为 Agent 失败 |

候选优化先在 dev 任务面形成方案，再以前瞻性计划评测；不根据测试集结果修改同版题目或评分。

对比规则：baseline/candidate 保持题目资产、模型、provider、采样、工具、有效预算一致，仅改变待检因素。每个方案先做一组有限探针，不能据单对声称稳定提升；若决定扩大重复评测，先登记题目、次数、顺序、停止条件与总预算。纳入所有启动与 NOT_SCORED，不只比较两边成功子样本。

发布或推广候选方案的必要条件：target/regression/hidden/workspace 没有新增回归，完成率不下降；用量差异和取舍真实报告。具体收益门槛在实验准备时按目标登记，不能看到结果后再挑指标。当前不存在“节省至少 20%”的证据，不将其写成承诺。

Phase 7B 全面收口另按既有 A–F 能力矩阵和非饱和评测要求执行：预注册任务选择、有效可评分性、重复运行结果、真实失败及行为对照、同协议参考结果。缺类或缺证据继续 NOT_CLOSED。若题面全部 FULL，不能为制造失败回改同版题目，应以新的前瞻题版扩展；这与单题基础验收是两个结论。

## 7. 独立窗口执行方式

| 窗口 | 工作 | 模型与强度 | 停止/交付 |
|---|---|---|---|
| W1 | 第一批测试契约与 lint 排除修复 | gpt-5.6-luna / max | 两类修改、定向/评测测试和 lint 真实结果 |
| W2 | 第二批按已确定方案建设 pilot 编排与离线 gate | gpt-5.6-luna / max | 离线 PASS；计划就绪，真实 API 未启动 |
| W3 | 第三批按已登记计划运行 HC08 一次 | gpt-5.6-luna / max | 四门与完整执行/用量事实；失败即停止追加启动 |
| W4 | 外部独立审查 | gpt-6.1-sol / high | ACCEPT、CHANGES_REQUIRED 或证据不足，限定本次里程碑 |

W1 → C1 清理 → W2 建设与 C2 清理 → W3 → W4 顺序推进，避免多个写窗口同时操作工作树。若需要开放式根因或复杂架构判断，由主窗口或沿用当前模型的分析窗口完成；方案固定后再交给 Luna Max。代码清理的具体边界见第 9 节。

每个窗口第一行按其权限使用 `$stop-that-shit change --` 或 `$stop-that-shit review --`，紧跟完整目标、边界、输入、输出和验收条件。沿用用户对结果自动回传当前窗口的明确授权，在提示中注明来自人类的授权及主窗口 `01a0f16f-9b6f-79a0-b59b-711039abecee`。若恢复自动续接，只追踪唯一活动窗口，完成后分析和最小修复，有效验收通过即停止。原前八批自动检查不要复用为无限扩大范围的后台任务。

立即派发 W1；完成回传后主窗口核对真实差异与检查结果，再确定 C1 的最小清理清单。后续窗口以最新进度记录和当前唯一活动窗口为准，不能因定时续接重复创建任务。

## 8. 项目证据与复查入口

- 前八批外审：`codex://threads/01a0fad4-5f96-7f52-aab1-95fdca5fc07e`。
- `../docs/long_task_roadmap.md`：terminal-native 定位；优先 loop 外设施和真实任务面。
- `docs/phase7b_v2_followup_20260924.md`：能力评测 NOT_CLOSED 的理由及历史可评分性问题。
- `docs/phase7b_r5_capability_matrix.md`：A–F 能力与题目质量约束。
- `docs/phase7b_hc02_budget_postmortem_20260927.md`：额度触顶、先探查后修改和未知根因边界。
- `docs/phase7b_hc02_prompt_ab_offline_correction_v1_20260929.md`：真实修改与验证间隔更正；单对用量结果。
- `experiments/phase7b_probe_audit/prompt_ab_single_pair_v2_plan_20260929.json`：55 响应、480 秒与单臂额度的既有参考；不是本次可直接执行的计划。
- `evals/coding_capability_v1/{loader,grader,run_manifest,runner,provenance}.py`：可复用的资产、评分、身份和执行接口。
- `evals/kama_eval/worker.py:294`、`evals/tests/test_worker_runtime.py:40`：本次确认的字段契约差异。

## 9. 实施中的代码清理与纠偏

### C1：现有职责拆分代码收口，在新实验身份冻结之前

范围：前八批涉及的 evaluator/runtime 新组件及其直接调用者。优先核对 `diagnostic_provider.py`、`behavior_diagnostics.py`、`run_manifest.py`、`run_events.py`、`finalization_facts.py`、`completion_reminders.py`、`response_contract.py`。每个候选清理必须有引用或调用路径证据。

主窗口先设计具体清单：区分没有调用者的新增内部 helper/import、已经由新组件承接的重复实现、失效或重复注释，以及有实际历史调用者的兼容导出。已有观察：`behavior_diagnostics.py` 同一函数前有三条重复职责注释，可合并成准确的一条；进一步代码删改需要真实引用证据。

保留有调用者或历史导入需求的兼容入口，保留冻结 runner、plan、manifest、原始轨迹、报告与题本，不按文件名“旧”或“未跟踪”判定为垃圾。没有可证明冗余的代码时，报告该阶段无可删除项即可，不为清理数量制造重构。

确定性清理窗口使用 gpt-5.6-luna/max，首行 `$stop-that-shit change --`，提示列出已查明的文件、理由与回归范围。清理不改变提示词、工具执行语义、错误分类、预算或恢复策略。若涉及行为，必须先回主窗口分析并更新方案，不能由执行窗口自行扩大范围。

验收：具体删除或合并的调用者检查、相应行为测试、受影响 Ruff、diff check；涉及 runtime 源码时补 mypy 和适当取消/恢复/收尾回归。仅注释清理无需重复全量测试。清理后记录当前实现身份，W2 再生成新计划。

### C2：新 pilot 代码收口，最终计划登记之前

在 W2 同一明确范围内完成：删去新 runner 无用 helper/import、重复参数来源和照搬历史全局变量接线；使用现有 harness 接口，不再复制评分器、workspace 差分、诊断 provider 或 usage 账本。

预算只有一处权威输入，plan、request、manifest 与结果使用同一有效配置；离线准备和真实执行路径清楚分离。禁止增加新调度框架、常驻服务或未被本次实验使用的可选功能。

先完成代码与离线检查，再登记最终 plan 的源码/hash。若清理后旧 plan 已登记，应保留旧版本并生成显式新版本，不能让执行入口自动接受变化。真实 trial 开始后不再修改该批 runner、runtime、evaluator 或 plan；新的必要修复进入下一版本，保留本批结果。

### 纠偏规则与本轮停止条件

执行窗口发现超出已定清单的失败或依赖时，完成已有授权且不依赖该问题的工作，回传具体证据和影响；主窗口选择最小修正、更新本方案与进度，再派发必要批次。不绕过 guard、不放松断言、不提高预算、不重写历史证据来取得通过。

本轮完成条件：W1 和两段清理收口；W2 离线 gate 与最终计划有效；HC08 一次真实 trial 的事实/评分/额度可复核；独立外审给出该有限里程碑 ACCEPT。性能优化仍为有证据才启动的条件性项，A–F 完整能力评测仍单独判断，不能因单题通过自动宣称 Phase 7B 全面收口。

若单次真实 trial 非 FULL，允许依据证据修复明确的工程缺陷并离线验证；已消费的一次真实启动不因修复重置。新的真实 trial 或 A/B 消费超出本次一次启动授权，需另行明确范围，定时循环不得自行加题或加额度。

## 10. 本轮执行进度

- 当前阶段：W1/C1/W2/C2/W2-R/W3/W4 全部完成；独立外审 ACCEPT，主窗口已登记本轮有限验收，无活动执行窗口。
- 后续：本轮结束，不自动派发优化、全面能力评测或新 trial。旧 v3 不执行，v4 已消费唯一真实启动，固定 live 记录保留。
- 自动续接：本轮验收通过，暂停 `kamaclaude` 自动检查；历史步骤与命令仅为证据，不是新的启动指令。

### W1 真实结果（2026-10-02）

- 已完成：`evals/tests/test_worker_runtime.py` 补齐两个预算元数据字段契约、默认/显式预算值与预算哈希测试；`pyproject.toml` 仅新增 `evals/coding_capability_v1/cases_hc_v2_dev/**` Ruff 排除。
- 定向验收：`pytest evals/tests/test_worker_runtime.py -q -p no:cacheprovider` 通过，6 passed in 4.10s。
- 评测套件验收：`pytest evals/tests evals/coding_capability_v1/tests -q -p no:cacheprovider` 通过，402 passed，6 warnings，132.93s；警告来自 Windows 临时测试目录清理权限，不影响通过结果。
- Ruff 验收：`ruff check src tests scripts evals/kama_eval evals/coding_capability_v1` 通过，输出 `All checks passed!`。
- 差异验收：`git diff --check` 返回码 0；仅有既有工作树的 LF/CRLF 转换提示。
- 身份核对：实施前后 `runtime_baseline_hash=030be22813892675646bf0ed33fb67aa73b90fd90966a7b315cbfd8ffd64405e`、`evaluation_protocol_hash=77db67486f616c28c003a5b2b378f9457737f33043f9e9542586871b577f6332` 保持不变；冻结 manifest、题本与历史证据未修改。
- W1 结果：PASS。未调用真实模型/API，未修改 runtime/evaluator 实现；后续由主窗口核对差异并设计 C1 清理清单。

### 主窗口核对与 C1/W2 纠偏（2026-10-02）

- W1 窗口：`01a0fb49-f90c-7330-ab34-f2ae0865cc7d`，已完成。主窗口核对精确字段断言、默认/显式预算与单变量哈希测试、fixture 排除；与本方案一致，不重新运行已通过套件。
- C1 引用检查：七个拆分组件的入口均由 loop、runner、worker 或 evaluator 调用；旧 DiagnosticProvider/异常与 runner 导出在测试中核对同对象身份。当前未确认可删除的实现/helper，不删除兼容入口或历史 runner。
- C1 本次确定清单：仅将 `evals/coding_capability_v1/behavior_diagnostics.py` 中 `_behavior_diagnostics` 前三条重复职责注释合并为一条，保留 final workspace diff、Bash 观测、trace-record 间隔以及不参与 reward 的语义。使用 AST 前后等价、受影响 Ruff/diff check 验收，不新增测试或重跑完整套件。
- C1 与 W2 可在同一确定性窗口中串行完成，先记录注释清理后 evaluator hash，再建设新 runner。C1 注释变化会改变 evaluator 内容身份；新 plan 必须使用清理后的实时身份，不照抄 W1 数值。
- W2 离线纠偏：现有 `worker._make_provider` 的 `KAMA_TEST_LLM=scripted` 分支使用固定列表/控制目录检查/写 proof/read/end_turn 脚本，不能解出 HC08。离线验收检查真实 worker→评分→归档可工作且评分如实（HC08 可评分 FAIL 是该脚本的合理结果）；不伪造 FULL，不向生产 worker 新增解题脚本或专用测试分支。
- W2 使用现有脚本化开关与 `tests/offline_replay.py`，offline 启动计数与授权的真实启动计数分开。真实 execute 禁止脚本化环境，不以 offline 结果冒充真实模型效果。
- W2 的 `--prepare`、`--offline-check`、`--execute` 分离。离线准备与检查不创建真实启动 ledger；最终 plan 在 C2 和必要离线检查完成后登记。运行时配置身份通过现有 `get_config`/环境解析读取，模型/provider 只核对授权值；不改持久配置，不输出凭据。

### W2/C1/C2 实际结果（2026-10-02）

- C1 已完成且范围收敛：仅合并 `behavior_diagnostics.py::_behavior_diagnostics` 前三条重复职责注释；保留 final workspace diff、Bash 观测、trace-record 间隔和“不参与 reward”的语义。清理前后 `ast.dump(ast.parse(...), include_attributes=False)` 相同，受影响 Ruff 通过；清理后 `evaluation_protocol_hash=603ede338f2d01fa380972ddc4a50c485f844aa4fe8e488904894ecf00bdcdb1`。
- W2 runner/test 已新增：`experiments/post_refactor_pilot_v1/run_pilot.py`、`tests/unit/test_post_refactor_pilot.py`。定向测试最终 `11 passed`；runner 与新测试 Ruff 均通过。C2 检查确认预算只有 `PilotProtocol` 一处权威来源，未复制 grader/workspace/diagnostic/usage 账本，未修改 runtime/worker/harness/CLI/case 资产。
- HC08 当前快照 preflight gate 最终通过：baseline target fail、baseline regression pass、oracle `5/5`、NOP rejected、workspace isolation、hidden isolation 均为 `true`。原资产 `case_hash=6a3d114ab4b5a7d198ccaf3f186cc2fc3a19c2af5007793918b797db3d466a2d`，原声明预算为 `34/120s`，有效新协议为 `55/480s`、`55` completed responses、`1,440,000` 含缓存 tokens，provider attempt/stream idle deadlines 均关闭。
- 历史 v3 计划 `experiments/post_refactor_pilot_v1/pilot_plan_v3.json` 与对应离线产物保留，但因 runner 变更已被 v4 superseded，旧 v3 命令不再执行；此前已登记的 `pilot_plan.json`、`pilot_plan_v2.json` 与对应离线产物同样保留，未被覆盖。
- 第一次 offline 运行真实暴露了既有 scripted provider 无 usage 时的 `TOKEN_USAGE_UNAVAILABLE`，保留于 `eval_output/post-refactor-pilot-v1-offline-3889f626cd01/`，没有把它计作能力结果。按主窗口纠偏，offline-only adapter 只停用 token ceiling，仍保留 `max_model_responses=55`、`max_steps=55`、wall `480s`；live execute 仍严格使用 `1,440,000` ceiling。该差异在 v3 的 request/manifest/report 中显式记录，offline 不冒充 live 协议。
- 最终 offline 链路产物为 `eval_output/post-refactor-pilot-v1-offline-v3-da84b9431e97/`：worker→外部 grader→trace/diagnostics archive gate 为 `true`，`real_api_called=false`，`capability_score_eligible=false`；真实评分为 `SCORED/FAIL`，四门为 target `false`、regression `true`、hidden `false`、workspace `true`。脚本没有 usage 事件，报告按约束写 input/output/cache/total/response count 为 `unknown`、`token_usage_complete=false`，未从 0 推断用量。该结果仅证明离线链路可如实执行、评分和归档，不证明 HC08 能力。
- 尚未执行 `--execute`，没有创建真实 live launch，也没有调用真实 API。下方 v3 命令已废止，W3 只能在主窗口核对后使用 v4：

  ```powershell
  .\.venv\Scripts\python.exe -B -m experiments.post_refactor_pilot_v1.run_pilot --execute --plan experiments/post_refactor_pilot_v1/pilot_plan_v4.json --output eval_output/post-refactor-pilot-v1-live-v4-c713c9bd9dfc
  ```

  该入口会在 provider 启动前核对计划指纹、runtime/evaluator/case/runner/Python、模型/provider、工具、有效配置、预算、提示身份、endpoint fingerprint、凭据存在和 fresh output；`KAMA_TEST_LLM` 任意测试模式会被拒绝，失败或未知结果不会自动重试。

### 主窗口 W2 核对与 W2-R 最小纠偏（2026-10-02）

- W2 窗口 `01a0fb59-e6b8-7573-ac49-8cd6d664f6ef` 已完成；主窗口核对其真实源码、11 个测试边界及离线报告。C1 注释收口、离线 token ceiling 差异和如实 SCORED/FAIL 的链路证据可复用。W3 暂不使用上文 v3 命令。
- 明确缺口：`_write_launch_record` 只在 `output_dir/launch.json` 独占创建；`execute` 换一个新输出目录即可再次进入 `_run_once`，现有测试只验证同一输出目录。这违反第 4 节“重复执行同一计划拒绝重启”及本轮只有一次真实启动的授权。
- W2-R 只修新 pilot runner/test：在固定实验目录建立一个稳定的 live 启动记录，覆盖该实验的计划版本和输出目录；使用现有独占 JSON 写入能力，在调用真实 trial 前占用。记录 plan 指纹和输出路径，首次失败或未知结果后仍保留并拒绝再次启动。offline 不创建或消耗该记录；不新增通用锁、重试、调度或恢复系统。
- 定向测试必须证明首次成功和首次异常后，换输出目录仍不会第二次调用 `_run_once`；offline 不占用 live 额度。测试将稳定记录路径替换到临时目录，绝不能在仓库写入真实 live 记录或调用 API。
- 完成修改和 C2 再核对后保留 v1/v2/v3 与旧离线证据，显式登记 `pilot_plan_v4.json`；核对实时源码身份，跑一次新版本离线 gate，提交准确 W3 命令。只运行受影响测试与 Ruff，不重跑未变 runtime/evaluator 全套。
- 源码修改前响应与用量在当前 runner 报告中固定为 unknown；W3 的只读结果整理必须从归档原始 usage 与源码变更事件对账补充独立分析产物，并注明未观察到修改或字段缺失的原因，不能以硬编码 unknown 代替有证据可计算的数据。最后修改后的验证和 trace-record 间隔继续复用已有指标；此分析不改已启动的源码/plan/评分器。
- W2-R 禁止 `--execute`；本轮真实启动次数仍为 0，必须由主窗口核对修正后再派发 W3。

### W2-R 实际结果（2026-10-02，窗口 `01a0fb7d-8bbf-79b3-b2da-1d25592e4ddf`）

- 修复范围仅为 `experiments/post_refactor_pilot_v1/run_pilot.py` 与 `tests/unit/test_post_refactor_pilot.py`：新增固定实验级 `experiments/post_refactor_pilot_v1/live_launch.json` 常量路径；live 使用既有 `_write_exclusive_json(..., mode="x")` 先独占固定记录、再写输出目录 `launch.json`，记录 `plan_fingerprint`、绝对 `output_dir`、`mode`、UTC 时间、`launch_count=1` 与 `retry_count=0`。首次 trial 异常后记录仍保留；offline 只写自己的 `offline_launch.json`，不创建或消耗固定 live 记录；未引入锁系统、registry、调度器或重试逻辑。
- `execute` 的受控单次测试覆盖首次正常与首次抛异常两条路径：更换输出目录再次执行均在 `_run_once` 前由固定记录拒绝，trial 替身调用次数保持 `1`；离线测试确认固定 live 记录不存在。定向测试为 `13 passed`；runner/test Ruff 为 `All checks passed!`；`git diff --check` 返回码 `0`（仅报告既有工作树的 LF/CRLF 提示）。
- C2 收口核对：预算唯一权威来源仍为 `PilotProtocol`，plan/request/manifest/result 沿用同一有效协议；无无用 helper/import 或重复评分、workspace、diagnostic、usage 实现；未修改 runtime、evaluator、worker、harness、CLI、工具白名单、提示或 case 资产。
- `--prepare` 仅执行一次并成功写入 `experiments/post_refactor_pilot_v1/pilot_plan_v4.json`，状态 `PREPARED_NOT_RUN`，`plan_revision=4`，`plan_fingerprint=c713c9bd9dfc7ac7705466eb2cb990d2a9ee039248676c7c94f5dee8576417e3`。v4 指纹：`runner_sha256=5dc9b7e5d9755401e4c1ba27a8f049c817b72e0e0afb8bd99d4fd1551236633d`，`runtime_baseline_hash=030be22813892675646bf0ed33fb67aa73b90fd90966a7b315cbfd8ffd64405e`，`evaluation_protocol_hash=603ede338f2d01fa380972ddc4a50c485f844aa4fe8e488904894ecf00bdcdb1`，`case_asset_hash=6a3d114ab4b5a7d198ccaf3f186cc2fc3a19c2af5007793918b797db3d466a2d`。preflight gate 为 `valid=true`、baseline target fail、baseline regression pass、oracle `5/5`、NOP rejected、workspace/hidden isolation 均 `true`；模型/provider 为 `deepseek-flash/anthropic`，有效协议为 `55 steps / 55 completed responses / 480s / 1,440,000` 含缓存 tokens，retry `0`。
- v4 离线 gate 仅执行一次，产物为 `eval_output/post-refactor-pilot-v1-offline-v4-c713c9bd9dfc/`，trial 目录为 `eval_output/post-refactor-pilot-v1-offline-v4-c713c9bd9dfc/HC08/trial-1/`。`validate_plan`/身份检查为 `PASS`，`real_api_called=false`，`capability_score_eligible=false`，worker→external grader→trace/diagnostics archive gate 为 `true`；真实离线评分如实为 `SCORED/FAIL`、`execution_outcome=COMPLETED`、`root_cause=NONE`，四门为 target `false`、regression `true`、hidden `false`、workspace `true`。offline-only token ceiling 为 `None`，仍保留 `max_model_responses=55`、`max_steps=55` 与 wall `480s`；脚本无 usage，input/output/cache/total/response count 均为 `unknown`，`token_usage_complete=false`，未将 unknown 写成零用量。
- v4 计划中的有效配置 hash 为 `58999dc3b872b1a16e8da022eb73a0ee996a16b6c53f332c37068c22587e8e06`，端点指纹与 prepare 一致（仅记录 `ANTHROPIC_BASE_URL=efdbb18afca76159`、`OPENAI_BASE_URL=null`），凭据仅记录存在性 `ANTHROPIC_API_KEY=true`；固定 live 记录路径仍不存在，本轮真实启动数 `0`，无新增 live 记录或真实 API 调用。
- W3 唯一下一步命令（主窗口核对 v4 后另行派发；本窗口未执行）：

  ```powershell
  .\.venv\Scripts\python.exe -B -m experiments.post_refactor_pilot_v1.run_pilot --execute --plan experiments/post_refactor_pilot_v1/pilot_plan_v4.json --output eval_output/post-refactor-pilot-v1-live-v4-c713c9bd9dfc
  ```

### 主窗口 W2-R 核对与 W3 派发（2026-10-02）

- W2-R 已完成。主窗口核对固定实验级独占记录及首次成功/异常后换目录拒绝的测试，复用 13 passed 与受影响 Ruff 证据；未重新运行测试。
- 实时 `validate_plan(v4)` 通过，凭据存在，未设置测试模式，固定 live 记录与选定 live 输出目录均不存在；模型、provider、步骤/响应/wall/token 配置符合授权，离线 manifest 身份与链路 gate 为 true。
- 回传中路径误写为 `c7139bd9dfc`，主窗口以实际文件修正为 `c713c9bd9dfc`；不改已有产物。以上 v4 命令使用正确前缀，v3 计划不执行。
- 下一唯一窗口为 W3：按已批准 v4 协议调用上述 execute 一次，失败不重启；结束后只读对账原始评分、用量、身份与首改/验证事实，独立补充分析产物并回传；主窗口据结果决定有限里程碑外审。

### W3 实际结果（2026-10-02，窗口 01a0fb8c-b3d4-7b11-a4fd-ff258fe7f8c4）

- 依据人类已明确授权自动回传的范围，启动前只读 validate_plan 为 PASS；v4 plan/runtime/evaluator/case/runner 身份一致，模型/provider 为 deepseek-flash/anthropic，凭据仅记录存在性为 ANTHROPIC_API_KEY=true，KAMA_TEST_LLM 未设置，固定 live 记录与目标 output 均不存在。
- 按批准命令仅启动 1 次真实 trial，未重试、未加题、未修改源码/计划/评分器；进程 exit code 为 0，launch_count=1、retry_count=0，wall time 为 16.406 秒。固定记录 experiments/post_refactor_pilot_v1/live_launch.json 与输出目录 eval_output/post-refactor-pilot-v1-live-v4-c713c9bd9dfc/launch.json 均保留本次事实。
- HC08 结果为 FULL/SCORED/COMPLETED/NONE；target、regression、hidden、workspace 四门均为 true，worker→external grader→trace/diagnostics archive chain gate 为 true。本窗口只报告该单题有限结果，不自称完整 A-F 能力或最终外审 ACCEPT。
- 原始 events/trace 有 8 个已完成 llm.response 与 8 个 llm.usage；用量为 input 6829、output 1500、cache_read 36480、cache_creation 0、含缓存合计 44809、provider response count 8，token_usage_complete=true。read_trial_usage 与 report 四分项一致，未将 unknown 推断为零。
- 首次源码改动前为 5 个已完成 llm.usage 响应，累计 input/output/cache_read/cache_creation/含缓存合计为 6081/943/15488/0/22512。唯一源码改动是结构化 edit 对 packaging/markers.py：events 第 56–57 行、trace 第 58–59 行；失败 Bash 的 workspace_changes=[]，后续 Bash 也为空，未观察到 Bash 源码改动。最后修改后的验证复用 behavior diagnostics：mutation_to_first_successful_verify_trace_record_delta=8，单位为 trace_records，verified_after_mutation=true 且 verified_after_last_mutation=true。
- runner、launch record 与 report 的 real_api_called 保持 unknown。独立分析记录了 live 响应/usage 证据及其限制，没有覆盖原始报告；独立产物为 eval_output/post-refactor-pilot-v1-live-v4-c713c9bd9dfc/trajectory_analysis.json 与 .md。完整原始 evidence 路径见该 JSON，包含 report/result/trial manifest/worker manifest/request/run manifest/diagnostics/trace/events/patch。

### 主窗口 W3 核对与 W4 外审派发（2026-10-02）

- 主窗口直接读取原始 report/result、固定 live 记录及独立分析，核对 FULL/SCORED、四门全 true、8 响应、44809 含缓存 tokens、16.406 秒与首改前 5 响应/22512 tokens；运行后实时 validate_plan 仍 PASS，报告指纹与 v4 一致。未重复启动或改源码，授权一次真实启动已经消费，不再派发 execute。
- 当前进入 W4，只读独立外审，模型 gpt-6.1-sol/high。核对本轮 W1/C1/W2/C2/W2-R 与当前 HC08 的原始证据及结论边界，不将 offline FAIL 算成能力试验，不因 real_api_called 字段保留 unknown 忽略真实响应/用量路径，也不无证据修改原报告。
- 外审结论回传后，若该有限里程碑 ACCEPT，主窗口登记验收和暂停本自动检查；若证据不足或必要修正，依据具体发现最小纠偏，不增加真实消费或宣称全面 A–F/性能验收。

### W4 独立外审与最终验收（2026-10-02）

- 外审窗口：`01a0fb9a-eccc-7a41-84c3-9a1666b70502`（gpt-6.1-sol/high，只读）；实际审查源码、测试、调用者、v4 身份及原始 grader/events/trace/diagnostics/patch，结论 **ACCEPT，无本轮阻断项**。未改工程文件、未新增 trial 或调用真实 API；完整审查文本留存于该窗口及主窗口自动回传消息。
- W1/C1/C2 与 W2-R 验收：精确字段契约、默认/显式预算与哈希断言、题本 lint 排除、C1 注释 AST 等价、七组件真实调用者、C2 单一预算与复用边界均满足。复用 W1 的 6 定向/402 评测测试通过及 Ruff 证据，W2-R 的 13 pilot 测试通过及 Ruff 证据；未为了最终验收重跑未变套件。
- 单次真实运行验收：HC08 v4 `FULL/SCORED/COMPLETED/NONE`，四门全通过；固定/输出启动记录对应同一 run，launch=1、trial retry=0。运行后主窗口与外审各自只读 `validate_plan(v4)` 均 PASS；plan/runtime/evaluator/case/runner/Python/模型/provider/预算/提示身份一致。
- 用量与行为验收：原始 8 response/8 usage 四分项完整，6829 input + 1500 output + 36480 cache-read + 0 cache-creation = 44809 含缓存 tokens，wall 16.406 秒。首改前 5 响应/22512 tokens；唯一源码 edit 后测试成功，最后修改后验证成立，间隔为 8 trace_records。原始证据与独立分析一致。
- 真实调用证据边界：外审核对未设置测试模式的启动证据、非 scripted worker→AnthropicProvider/SDK 路径及 8 个成功 provider 阶段/非脚本响应/完整 usage，认为足以支持本次真实 provider trial。原报告硬编码 `real_api_called=unknown` 保留，不为补布尔字段重跑或覆盖证据。trial retry=0 不被解释为网络传输层绝对零重试；token 阈值仍是完整响应后检查，不是金额硬上限。
- 验收范围仅为本轮清理与评测收口、当前模型/预算下 HC08 1/1 基础可运行；offline FAIL 不计能力结果。全面 A–F 能力与稳定性能/token 收益不由单题证明，Phase 7B 全面收口继续单独判断，旧 R5 身份仍拒绝。
- 本轮已结束，主窗口按已批准停止条件暂停 `kamaclaude` 自动检查；不再派发执行/外审窗口或消耗真实额度。历史资产、旧计划、原始报告与固定 live 启动记录全部保留。

