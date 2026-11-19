# Langfuse 评测适配器复核修复

> 历史参考，非执行计划。Docker 路线已取消；本文的命令、旧授权、预算和当时状态只用于解释历史结果，不得据此启动服务、运行批次或安排验收。当前范围见 [learning/README](../../README.md#当前范围)。

记录日期：2026-10-23。源码基线仍为 `130f4edefebdd6e0191fd9f97da930169912dce5`；变更只在 `learning/`，没有修改 `nanobot/`、`tests/` 或 `pyproject.toml`。修复对象是 `learning/langfuse_eval.py` 中三项独立复现：资源清理晚于 grading、tool span 生命周期与真实工具执行错位、grader 故障被计作业务失败。

## 修复行为

`_run_nanobot_trial()` 在所有完成、流异常或取消路径上先关闭 `RunStream`，再关闭 `Nanobot`；Nanobot 关闭会清理 exec sessions。总时长 budget 通过取消同一路径执行清理，只有清理成功后才能继续 grading。清理异常会写入 evidence、将 trial 标为 `harness_invalid` 并跳过 grader；预算超时且清理成功时保留为有效的 `budget_exceeded`／`not_run`，不把未知验收伪造成 fail score。

tool observation 在消耗到 SDK `tool.started` 时创建，并在同一 `tool_call_id`／iteration 的 `tool.completed` 或 `tool.failed` 到达时更新和结束。它量度 SDK 分派到 after_iteration 终态的时间；`tool.completed` 表示本次工具调用返回，即使 `exec` 返回后台 session ID，也不代表子进程结束。未观察到终态的 span 以 `terminal_not_observed` 和 unknown 状态结束；未匹配的 terminal event 单独保留，不创建虚构 span。最终 tool message 只附加到 trial summary，不再修改已结束的 span。

`_grade()` 现在把 grader 缺失、启动失败、超时、非 JSON 输出、无效 schema 和不符合退出码契约的 JSON 标为无效，并保留 stderr、stdout 和具体原因。符合 schema 且退出码一致的 grader 业务失败仍是有效 `fail`。真实评测输出分开记录 `trial_validity` 与 `grade_outcome`：有效 pass/fail 增加 `N_valid`，harness invalid 增加 `N_invalid`，预算内未评分项为 `not_run`。Langfuse evaluator 对 invalid／not_run 返回空结果，只为有效 pass/fail 创建 categorical score。

每项真实 runner 输出会立即保存到仓库外的 `trials/<trial_id>.json`，包括 experiment ID/run name、Experiment item 与 Agent trace ID、usage 及来源、工具 observation、grader 完整输出／原因和计数状态。文件名必须安全且已存在的证据不会被覆盖；Experiment item 汇总另存为 `experiment-items.json`。

## 修复前复现

原始审查材料保存在 `D:\code\nanobot-runs\langfuse-review-20261023`。复现显示工具 span 仅 `0.0001896s`，且在最终模型 span 结束后才开始；背景 exec 在 trial 返回后约 2.3 秒写入 marker，返回时仍有一个 live session；缺少 grader 文件导致退出码 2，但旧计数仍为 `N_valid=1`。本轮将原始材料复制到 `D:\code\nanobot-runs\langfuse-native-fix-20261023`，未覆盖原目录。

## 修复后证据

本机定向复核使用本地 scripted HTTP/SSE provider、Nanobot SDK、Langfuse `run_experiment()` 和 `InMemorySpanExporter`；所有模型地址均为本机 fixture，Langfuse backend 地址为关闭的 loopback 端口，密钥值均为合成字符串。主结果在 `D:\code\nanobot-runs\langfuse-native-fix-20261023\repair-final\live-experiment-result.json`，断言全部通过：官方 Experiment 的三项输出为 1 pass、1 valid fail、1 harness invalid，invalid 项没有 score；Experiment item trace ID 与 Agent root trace ID 一致；Agent span 位于 `experiment-item-task` 下，模型和工具 spans 都以 Agent 为父级。

该复核中的真实本机 `exec` span 持续 `1.2265448s`，且在最后一个模型 span 结束前结束；错误参数调用的 tool span 终态仍为 `tool.failed`。缺少 grader、非 JSON、schema 不完整、grader 超时和内部 pytest `TimeoutExpired` 均被识别为 invalid，并保留可归因信息。SDK 输出、每个 trial JSON 和 span 时间戳均在结果文件及相邻 `experiment-run/` 目录保存。

背景进程复核在 grader 调用时观察到 marker 不存在、exec session 数为 0；工具结果仍如实标为 `tool.completed` 并保留“后台 session 仍活跃”的返回文本。trial 返回后 2.3 秒 marker 仍不存在。总时长复核使真实本地 SSE 请求在第二个模型响应延迟期间超时，观察到 `request_count=2`、session 数为 0、marker 在返回时和 3.3 秒后均不存在；该项为 `budget_exceeded`、`trial_validity=valid`、`grade_outcome=not_run`、`usage_status=unknown`，计数为 `N_attempt=1,N_valid=1,N_pass=0,N_invalid=0`。

资源生命周期复核在 `D:\code\nanobot-runs\langfuse-native-fix-20261023\lifecycle-verified\lifecycle-result.json`，成功、公开流异常和取消路径都各自关闭 `RunStream` 与 Nanobot；注入的 Agent 关闭错误令 grader 调用数为 0，并计为 `N_invalid=1`。复制的原始复现探针在修复后再次运行，结果见 `D:\code\nanobot-runs\langfuse-native-fix-20261023\review-after-fix\probe-summary.json`：0.8 秒 exec 的 span 为 `0.7700456s` 且未晚于最后模型 span，背景 marker 在返回及 2.3 秒后均不存在，缺少 grader 计入 `N_invalid=1`。

原有 12 项 offline assertions 在最终代码上运行一次并全部通过，摘要在 `D:\code\nanobot-runs\langfuse-native-fix-20261023\evidence\offline-20261023T045935436135Z\offline-summary.json`。它们仍验证 SDK tool loop、错误参数恢复、OpenInference 插桩对照、provider 400、OTLP sink 和原有 pass/fail Experiment。外部 `grade_v2.py` SHA-256 仍是 `f12dc0140a018c8552e91559a2733ef7c7871ec2a521e9de5c7d5c398efe11c2`，与已复核 fixture metadata 一致，因此没有重跑 fixture 全集。

首次定向探针有一个 timeout case 漏掉本机配置替换；它写入默认 endpoint 和占位 key，但 Nanobot 配置环境变量解析因 `${DEEPSEEK_API_KEY}` 未设置而在 provider 构造前得到 `ConfigLoadError`，没有创建模型请求。该次结果保留在原始 probe 文件且明确排除。最终通过的 timeout 复核在独立目录重新运行，并使用本地 scripted provider。没有读取仓库根 `.env`，没有装载真实服务凭据；正式 DeepSeek trial 计数仍为 0。

## 固定上游研究引用

Langfuse Python SDK span 与 Experiment evaluator 行为按 `v5.0.4` tag 复核，该 tag 固定到 commit `1eb1be395ef35b3e8c8727a1321ad41d9e8d8c0b`：[span.py](https://github.com/langfuse/langfuse-python/blob/v5.0.4/langfuse/_client/span.py)、[experiment.py](https://github.com/langfuse/langfuse-python/blob/v5.0.4/langfuse/experiment.py)。空 evaluator result 不生成 score；SDK span 在 `.end()` 后已结束，因此完整工具结果只留在 trial summary。

Langfuse instrumentation 文档固定到 `langfuse-docs` commit `a34dd54d054093c13066c886f7d9dc54e2314f1b`：[instrumentation.mdx](https://github.com/langfuse/langfuse-docs/blob/a34dd54d054093c13066c886f7d9dc54e2314f1b/content/docs/observability/sdk/instrumentation.mdx)。

运行结果与用量对象的对照阅读固定到 OpenAI Agents Python commit `0dc4cf152bff1f50bdc0e41f28808563406545b2`：[result.py](https://github.com/openai/openai-agents-python/blob/0dc4cf152bff1f50bdc0e41f28808563406545b2/src/agents/result.py)。Inspect 的 unscored metric sentinel 对照固定到 Inspect commit `a8f5015d4d8cbde4d5a14a1d6ecc5fd685f7a45c`：[_metric.py](https://github.com/UKGovernmentBEIS/inspect_ai/blob/a8f5015d4d8cbde4d5a14a1d6ecc5fd685f7a45c/src/inspect_ai/scorer/_metric.py)；Nanobot Langfuse 适配器没有引入该 sentinel，而是让无效 Experiment item 返回空 evaluator 结果。

## 环境边界

复核使用仓库外 venv：Python `3.13.2`、Langfuse `5.0.4`、OpenAI `3.36.0`、OpenInference `0.1.65`。没有新增 runtime dependency，也没有修改固定 HEAD。仓库根 `.env` 未读取，真实模型／真实凭据／Docker 均未使用。Docker daemon 仍不可连接，因此本轮只证明 SDK/in-memory/local SSE 机制，Langfuse backend、UI 和平台端 score/trace 查询仍待环境可用后验证。

## 2026-10-23：usage 来源与 grader 超时归因 follow-up

复核范围限于 `learning/langfuse_eval.py` 和外部 grader，不修改 `nanobot/`、`tests/`、`pyproject.toml` 或依赖。`_usage_dict()` 优先调用 canonical `LLMUsage.to_dict()`，trial 明确保存 `source`、`reported_tokens`、`estimated_tokens`，顶层 `usage_status` 不再把任何非空 usage 都写成 reported。预算账本同时累计两种 token；estimated、mixed、unknown 或缺少来源时，本 trial 仍执行 grading 与计数，但停止下一项真实请求。`estimated_cost_usd` 附带 input/output 价格估算依据，明确是估算值，不是 provider usage 或最终账单。

新增外部 [grade_v3.py](D:/code/nanobot-runs/langfuse-native-20261023/graders/grade_v3.py)，保留 [grade_v2.py](D:/code/nanobot-runs/langfuse-native-20261023/graders/grade_v2.py) 原文件和历史 fixtures。v3 将 public pytest 与动态导入／隐藏行为放在限时子进程中，默认上限分别为 120 秒和 10 秒；候选与固定参考修复在相同阶段限时下对照。参考 public/hidden 控制通过后，候选阶段的明确失败或超时是有效业务 fail；参考控制、pytest 环境、worker 协议、进程启动或 grader 外层 timeout 无法确认时返回 invalid。外层 `subprocess.run(timeout=...)` 仍然只表示归因未明。低于默认值的 2 秒上限仅由本地探针显式传入，用于复现，不改变 v3 默认值。

新证据保存在 `D:\code\nanobot-runs\langfuse-followup-fix-20261023`。`grader-v3/results.json` 显示三份 initial 均为 valid fail、三份 reference 均 pass，旧 bad clamp fixture 仍 fail；`timeout-and-invalid-results.json` 记录 public 与 hidden 候选超时都在参考控制通过后成为 valid fail，缺参考控制为 invalid。`grader-v3/logs/` 保留阶段原始 stdout/stderr。原 v2 grader SHA-256 仍为 `f12dc0140a018c8552e91559a2733ef7c7871ec2a521e9de5c7d5c398efe11c2`；新 v3 SHA-256 为 `5eabe4397e4df2b5d80ac4b1f70e28da607edc06d08aa5ddfc7825a4fb4e64db`。

本机原生 Nanobot SDK 与 HTTP/SSE fixture 的 usage 证据位于 `integration-final/integration-result.json`：reported 为 262 reported／0 estimated tokens；estimated 保留 2,978 estimated tokens；mixed 保留 132 reported／3,151 estimated tokens。每次 cost 都仅是本地价格估算。两项真实 Experiment 调用均显式 `max_concurrency=1`；usage budget probe 在 estimated 首项完成 grading 后将第二项标为 `not_started`。主 Experiment 结果为 1 pass、1 valid fail、1 public-timeout valid fail、1 grader invalid；四个 Experiment item trace ID 均与 Agent trace ID 对应，invalid item 的 evaluations 为空，计数是 `N_plan=4,N_attempt=4,N_valid=3,N_pass=1,N_invalid=1`。该本地 OTLP sink 只接收 spans，不是 Langfuse 控制面；SDK 的 in-memory `ExperimentResult` 与本机 span 是本次依据，平台 UI 和后台 score 写入没有验证，日志保留了 OTLP-only sink 不支持的控制面请求。新跑原有 12 项离线断言结果为 12/12，通过摘要在 `evidence/offline-20261023T054910111786Z/offline-summary.json`。真实 DeepSeek 请求仍为 0；无 `.env` 读取、真实凭据、Docker 或 SaaS 请求。

## 外部方法与语义核对

Langfuse token/cost 文档固定在 `langfuse-docs` commit `a34dd54d054093c13066c886f7d9dc54e2314f1b`：[token and cost tracking](https://github.com/langfuse/langfuse-docs/blob/a34dd54d054093c13066c886f7d9dc54e2314f1b/content/docs/observability/features/token-and-cost-tracking.mdx)。文档区分 ingested 与 inferred usage/cost，并说明已摄入值优先；据此保留本地 RunResult 的报告与估算来源，避免把本地估算冒充 provider 报告。

Python `3.13` 的 [subprocess 文档](https://docs.python.org/3.13/library/subprocess.html) 说明 `run(timeout=...)` 超时会终止并等待子进程，然后抛出 `TimeoutExpired`；文档也说明进程创建本身未必能被该上限中断。该行为支撑阶段执行隔离，不单独决定 timeout 应记业务失败还是 harness invalid。v3 用同限时参考控制来决定候选阶段 timeout 的归因，这是本题明确的评测策略。

[SWE-bench harness](https://github.com/swe-bench/SWE-bench/blob/02e7a74ffd0b707aab73d203fe87bdc7c76afc8e/swebench/harness/run_evaluation.py) 固定到 `SWE-bench` commit `02e7a74ffd0b707aab73d203fe87bdc7c76afc8e`，作为把测试执行与 harness 生命周期分层的实现对照；它的 container `EvaluationError` 语义不等同于本题的 valid/invalid 口径。

Inspect AI 的 [`Score.reason`](https://github.com/UKGovernmentBEIS/inspect_ai/blob/a8f5015d4d8cbde4d5a14a1d6ecc5fd685f7a45c/src/inspect_ai/scorer/_metric.py) 源码固定到 commit `a8f5015d4d8cbde4d5a14a1d6ecc5fd685f7a45c`；相关 [issue #4567](https://github.com/UKGovernmentBEIS/inspect_ai/issues/4567) 已通过 #4629 关闭，讨论将机器可读评分原因与模型错误分开。Inspect Evals [issue #2599](https://github.com/UKGovernmentBEIS/inspect_evals/issues/2599) 在 2026-10-23 仍为 open，问题本身还在讨论 grader／sandbox／dependency failure 的结果政策；本文没有把它写成已解决的上游规则。`inspect_ai`、`inspect_evals`、`SWE-bench` 和 `langfuse-docs` 的远端 main commit SHA 均通过该仓库的只读 `git ls-remote` 查询取得。

## 2026-10-23：候选公开测试边界归因 follow-up

复审复现显示，候选通过 write_file 将公开测试改为空内容时，Nanobot 的工具调用和 Agent 都正常完成，但 v3 pytest 返回“未收集测试”，旧适配器把它作为 harness_invalid，令该候选不进入有效分母；直接删除测试文件则更早因候选预检返回 invalid。复审材料原件保留在 D:\code\nanobot-runs\langfuse-v3-review-20261023，本轮将探针复制到新目录运行，没有覆盖原文件或 v3 grader。

修复方案是新增外部 grade_v4.py 并切换适配器版本。grader 首先验证冻结初态和参考实现的目标源码及公开测试仍存在且非空；随后运行参考公开控制，再在候选 pytest 和隐藏动态导入之前，复用文件快照边界规则比较候选与冻结初态。候选测试被改写、清空或删除，以及新增非目标文件，都会返回 grader_status=valid、passed=false、boundary_passed=false，并准确列入 unexpected_changes；没有执行的候选阶段以 status=skipped 明示。最终候选执行后的边界检查仍保留，用来捕捉候选阶段中的其他越界副作用。初态或参考态的可信公开测试缺失仍返回 grader_status=invalid，不会生成 score；没有恢复测试文件、重新向 Agent 要求修改或用清理动作隐藏越界。

边界探针证据位于 D:\code\nanobot-runs\langfuse-boundary-fix-20261023\boundary-summary.json 和 boundary-probe.log。真实 Nanobot SDK／本机 HTTP-SSE Agent 通过 write_file 清空 tests/test_totals.py 后得到 trial_validity=valid、grade_outcome=fail、boundary_passed=false、public_stage=skipped、unexpected_changes=["tests/test_totals.py"]，计数为 N_attempt=1,N_valid=1,N_pass=0,N_invalid=0；直接删除候选测试也为相同有效边界失败。

独立官方 Langfuse SDK run_experiment(max_concurrency=1) 证据位于 D:\code\nanobot-runs\langfuse-boundary-fix-20261023\official-experiment-v4\experiment-result.json，运行日志为证据根目录下的 official-experiment-v4.log，可复现脚本为 v4_experiment_probe.py。七项 Experiment 结果为：参考实现 pass 并有 pass score；普通错误实现为有效 fail 并有 fail score；候选清空测试、新增非目标文件、删除测试均为有效 fail 并有 fail score；初始可信测试缺失和参考可信测试缺失均为 harness_invalid 且 evaluations 为空。四个本机 SSE Agent 场景计数 N_plan=4,N_attempt=4,N_valid=4,N_pass=1,N_invalid=0；三项直接 grader 检查单独展示在 Experiment 内，不计入 Agent counters。8 项回归断言全部为 true。v4 SHA-256 为 d61a8385c2417d5361e5112c850a28217c083f4b60a23039d88369b9b6c52fed；v2 和 v3 文件哈希仍分别为 f12dc0140a018c8552e91559a2733ef7c7871ec2a521e9de5c7d5c398efe11c2 与 5eabe4397e4df2b5d80ac4b1f70e28da607edc06d08aa5ddfc7825a4fb4e64db。

pytest 官方将退出码 5 定义为没有收集到测试，而不是单独认定为基础设施故障；本题根据候选与冻结快照差异把被候选改坏或删除的测试认定为边界失败（[pytest exit codes](https://docs.pytest.org/en/stable/reference/exit-codes.html)）。Inspect Evals 的 [issue #2599](https://github.com/UKGovernmentBEIS/inspect_evals/issues/2599) 在本次核查时仍为 open，grader、sandbox 与依赖失败归因仍是上游讨论中的政策问题；这里记录的是本题既定口径，不宣称为统一行业标准。

本轮只做了适配器与外部 grader 的语法编译、v4 定向归因和官方本机 Experiment；没有重跑原 12 项 offline assertions。之前的 v3 usage source、候选 public/hidden timeout 和 12 项 offline 证据继续作为 v3 版本证据保留；v4 只改变边界审计时机与 skipped 阶段 schema，这些既有路径没有被本次证明为新的 v4 结果。所有模型调用仅到合成本机 SSE，span 到临时本机 OTLP protobuf sink；没有真实 provider 请求、真实服务凭据、仓库根 .env 读取、Docker、WSL 或 SaaS。OTLP sink 不提供 Langfuse 控制面，ExperimentResult 的 in-memory scores 与 spans 已观察到，但平台端 score 存储和 UI 未验证。
