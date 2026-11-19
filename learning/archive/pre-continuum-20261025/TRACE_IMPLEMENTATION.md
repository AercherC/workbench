# 本地执行 trace 与离线汇总

> 历史参考，非执行计划。Docker 路线已取消；本文的命令、旧授权、预算和当时状态只用于解释历史结果，不得据此启动服务、运行批次或安排验收。当前范围见 [learning/README](../../README.md#当前范围)。

> 状态（2026-10-23）：本文件以下内容是已退役自定义 JSONL recorder 的历史设计和试验记录；Inspect bridge 也已退役。当前入口是 [Nanobot 原生 Langfuse 基线](../../BASELINE.md) 与 [langfuse_eval.py](../../langfuse_eval.py)，历史源文件副本和 `.eval` 记录均保留在仓库外归档目录。

日期：2026-10-22。源码基线：`130f4edefebdd6e0191fd9f97da930169912dce5`。初始阶段在 `learning/` 增加一个单 Agent、单 trial 的本地 JSONL 适配器与 scripted smoke；随后按新复现证据修复三个生命周期缺陷，具体的适配层与最小运行时差异见文末 follow-up。

## 开源代码研究

| 仓库与固定版本 | 阅读的源码和许可证 | 具体观察 | 采用边界 |
| --- | --- | --- | --- |
| [langfuse/langfuse-python](https://github.com/langfuse/langfuse-python/tree/d2222a535f5d97f3c8262d80f23ba64d93f60ea6)，commit `d2222a535f5d97f3c8262d80f23ba64d93f60ea6` | [`langfuse/_client/client.py::Langfuse.start_as_current_observation`](https://github.com/langfuse/langfuse-python/blob/d2222a535f5d97f3c8262d80f23ba64d93f60ea6/langfuse/_client/client.py)；[MIT LICENSE](https://github.com/langfuse/langfuse-python/blob/d2222a535f5d97f3c8262d80f23ba64d93f60ea6/LICENSE)，Copyright (c) 2022 Finto Technologies | context manager 为 span、agent、tool、generation 观察建立父子关系并管理生命周期；接口包含输入、输出、模型和用量。 | 借鉴“运行跨度和模型生成是不同观察类型”的字段组织；没有复制代码。当前任务不需要 SDK、OTel 运行时或远端摄取，因此不安装 Langfuse，也不创建服务端 trace。 |
| [UKGovernmentBEIS/inspect_ai](https://github.com/UKGovernmentBEIS/inspect_ai/tree/44ff4188232418ead18467596909272850483951)，commit `44ff4188232418ead18467596909272850483951` | [`src/inspect_ai/log/_log.py::EvalSample`、`EvalSampleSummary`](https://github.com/UKGovernmentBEIS/inspect_ai/blob/44ff4188232418ead18467596909272850483951/src/inspect_ai/log/_log.py)；[MIT LICENSE](https://github.com/UKGovernmentBEIS/inspect_ai/blob/44ff4188232418ead18467596909272850483951/LICENSE)，Copyright (c) 2024 UK AI Security Institute | 样本 ID、消息、模型输出、评分、用量、耗时、错误、限制和完成状态分开保存；`completed` 与 `scores` 是不同字段。 | 借鉴运行状态与 grader 评分分离、每个 trial 独立标识的结构；没有复制代码或安装框架。Inspect AI 同时提供完整 task、solver、scorer 与 sandbox 系统，对单一离线 trace smoke 过宽。 |
| [openai/openai-agents-python](https://github.com/openai/openai-agents-python/tree/841dfdd938bfd4ca052475eb76d6245a356868e0)，commit `841dfdd938bfd4ca052475eb76d6245a356868e0` | [`src/agents/run_internal/tool_execution.py::_FunctionToolBatchExecutor._run_single_tool`](https://github.com/openai/openai-agents-python/blob/841dfdd938bfd4ca052475eb76d6245a356868e0/src/agents/run_internal/tool_execution.py)、[`src/agents/tool.py::_invoke_function_tool_with_metadata`、`FunctionToolResult`](https://github.com/openai/openai-agents-python/blob/841dfdd938bfd4ca052475eb76d6245a356868e0/src/agents/tool.py)、[`src/agents/tracing/spans.py::SpanError`](https://github.com/openai/openai-agents-python/blob/841dfdd938bfd4ca052475eb76d6245a356868e0/src/agents/tracing/spans.py)；[MIT LICENSE](https://github.com/openai/openai-agents-python/blob/841dfdd938bfd4ca052475eb76d6245a356868e0/LICENSE)，Copyright (c) 2025 OpenAI | 每个函数工具调用使用结构化 `FunctionToolResult`；timeout 由 `ToolTimeoutError` 和明确配置分支处理，普通调用失败与 SDK 生成的 timeout 输出保留不同信息。其 function span 在 approval 检查前开始，所以 span 起点并不等价于实际执行开始。 | 借鉴将 timeout 类型通过结构化结果携带，而不从错误文本猜测；对 start 语义采用 nanobot 校验后的 `before_execute_tool`，不照搬 approval 前 span 边界。没有复制代码或安装 Agents SDK。 |

三个仓库在引用的 commit 都是 MIT 许可，允许在保留版权和许可声明的前提下复用；本实现只采用设计思想，未复制代码，因此没有新增第三方代码归属文件。搜索和阅读聚焦真实源码与许可文件，没有执行下载脚本或安装候选框架。

## nanobot 现有边界与设计

`AgentHook` 已覆盖 run、iteration、工具分派、校验后的单工具执行前后和退出；`LLMProvider` 的 `set_llm_call_observer()` 能报告 nanobot retry 管理器看见的 provider attempt；因此无需修改关键 Runner 控制流。独立的学习适配器负责本地持久化和离线汇总，行动、错误恢复和停止策略仍由 Runner 与工具执行层决定。

本地事件以 `trial_id`、`task_id`、`variant` 关联。模型请求在 `AgentRunner -> LLMProvider.chat_stream_with_retry` 边界快照，位置在上下文治理之后、provider 协议转换之前，标记为经过脱敏的 application request，而不是 wire payload。Provider observer 记录每个 nanobot retry-managed attempt 的耗时、结束原因和 reported／estimated／unknown 用量；本练习给每个 trial 使用独立 provider 实例，并通过 `ContextVar` 将 attempt 明确关联到逻辑请求，不依赖时间邻近或 iteration 计数。

每个工具调用先记 provider response 中的提议，再记 Runner 分派；`before_execute_tool` 位于参数解析与校验之后，才记实际开始。运行结束后按 `tool_call_id` 和原始返回事件关联终态，因此未知工具和参数拒绝不会被算成执行失败或执行成功。成功、失败、取消、超时、unknown 只描述工具执行；预执行拒绝和未分派调用单列。工具成功、Runner completed 和 grader pass 保持三个不同概念。

记录器剔除 reasoning 字段，对常见 credential 字段、令牌格式和绝对路径做脱敏；不保存隐藏思维链。每个事件包含 schema version、事件 ID、UTC 时间和 trial 关联键。摘要从已经落盘的 JSONL 重读事件，核对请求/响应、attempt/请求、工具提议/分派/终态关联；缺事件、重复终态、JSONL 损坏、写盘错误或 instrumentation error 会令 `trace_complete=false` 和 `trial_validity=harness_invalid`。记录 hook 是 fail-open，不让观测错误改变 Agent 行为。

精确边界和仍不可见的信息明确如下：`before_iteration.messages` 是治理前消息，未当作模型输入；SDK 的 `tool.started` 可能早于工具校验，不作为真实执行开始；provider observer 不带 session/trial ID，不能供并发 trial 按时间拼接；主循环轮数不替代 provider 请求和 retry attempt 数；provider SDK 内部 HTTP retries、wire payload 和价格均不在此次 scripted provider 边界内，分别记为未观测或未计算。

## 记录结构与统计口径

`model_request` 保存 Runner 传给 provider 的应用级消息、工具 schema 和非敏感生成参数；`model_response` 保存可见内容、finish reason、调用 ID 和参数；`provider_attempt` 保存每一次可观察重试尝试和用量；`tool_proposed`、`tool_dispatched`、`tool_execution_started`、`tool_terminal` 分别表示模型提议、Runner 分派、实际开始及终态。provider 请求 ID、工具请求 ID、iteration 分开记录。

`usage.status` 允许 `reported`、`estimated`、`mixed` 和 `unknown`。工具执行成功率分母是实际开始的执行数，预执行拒绝单独计数；模型任务通过率没有 grader 时是 `null`。正式 evaluation 的 `N_plan`、`N_attempt`、`N_valid`、`N_pass` 在这个 synthetic demo 中都为 0，避免把一次 scripted smoke 混入真实模型效果。

## 适配器与上游的差异

学习适配器位于 `learning/trace_support.py` 和 `learning/test_local_trace.py`，复用 `AgentHook`、`LLMProvider` observer、`AgentRunner`、测试辅助函数 `_tools` 与 `make_run_spec`。follow-up 没有改 Runner 或 provider 控制策略；为让适配器拿到可靠的 shell 超时类别，对 `ToolResult` 增加默认空的可选 `error_kind`，并由 shell session 的结构化 `poll.timed_out` 设置、由 registry 重包装时保留。现有 `ToolResult.error(content)` 调用与字符串内容保持兼容，普通错误没有类别仍为 `failed`；没有该类别且缺少终态事件时仍保留 `unknown`。将来真实模型对照需把同一 trial writer 接到选定 provider 的同一请求边界，并确认 per-trial attempt 关联；本次没有声称覆盖所有 provider，也不把这个测试适配器称为通用代理。

## 复跑命令

从仓库根目录运行。为避免覆盖之前的证据，每次复跑都把 `$traceDir` 改为一个新的空目录；测试将原始 JSONL、环境／依赖快照和 pytest 输出保存在该目录。

```powershell
$traceDir = 'D:\code\nanobot-runs\trace-lifecycle-fix-20261022\regression-rerun'
if (Test-Path -LiteralPath $traceDir) { throw "Output directory already exists: $traceDir" }
New-Item -ItemType Directory -Path $traceDir | Out-Null
$env:NANOBOT_TRACE_OUTPUT_DIR = $traceDir
$env:PYTHONPATH = (Join-Path (Get-Location) 'tests')
$env:PYTHONUTF8 = '1'
& .\.venv\Scripts\python.exe -m pytest -q -s learning/test_local_trace.py *> (Join-Path $traceDir 'pytest.log')
$testExit = $LASTEXITCODE
Get-Content (Join-Path $traceDir 'pytest.log')
if ($testExit -ne 0) { exit $testExit }
```

输出根目录包括每个用例自己的 `trace.jsonl`、`summary.json`、`environment.json`、`dependencies.txt` 和根级 `pytest.log`。测试覆盖真实临时文件 `ReadFileTool`、拒绝响应、同一 iteration 内 malformed-response recovery、真实 `ExecTool` 超时和普通文件读取错误；不需要凭据、模型网络或外部观测服务。

## 实际离线结果与限制

初始 smoke 结果保存在 `D:\code\nanobot-runs\local-trace-closure-20261022-final2`；本次修复前的复现副本与日志在 `D:\code\nanobot-runs\trace-lifecycle-fix-20261022\baseline`，最终回归日志和四组原始轨迹在 `D:\code\nanobot-runs\trace-lifecycle-fix-20261022\regression`。四组结果均为 `trace_complete=true`、`trace_issues=[]`；正常 smoke 有 2 个逻辑请求／attempt、1 次文件读取成功和 1 次预执行拒绝；拒绝 case 将 1 个提议关联到 `model-call-1` 的 `not_dispatched/response_not_tool_eligible`；malformed recovery 保留首个请求 `model-call-1` 的提议与 `runner_filtered_call` 终态，同时第二个请求返回正常答案；shell case 的 `max_runtime` 记为 `timeout`，缺失文件错误仍为 `failed`。最终定向命令结果为 `4 passed in 3.92s`。

这是 deterministic harness demonstration，不是 model trial、修复任务 grader 或真实成功率。真实模型 trial 数、真实任务通过率、工具恢复率、成本、SDK 内部 HTTP 重试和 sandbox 结果仍为 N/A／未观测；未使用离线用例成功率替代这些指标。主循环、Runner 与 provider 仍以固定上游 commit 为基线；只有为 timeout 结果携带已存在的结构化 poll 状态，新增了 `ToolResult.error_kind` 的最小可选元数据。

## 生命周期缺陷 follow-up

修复前先读取了 `D:\code\nanobot-runs\trace-review-20261022` 中的 `probe.py`、`probe.log` 和三个 JSONL／摘要，并在新目录 `D:\code\nanobot-runs\trace-lifecycle-fix-20261022\baseline` 重新运行原探针，原证据没有覆盖。三个错误均重现：refusal 分支把提议当执行批次产生 `tool_result_alignment`；malformed response 在 `_request_model` 同一 iteration 内触发第二个逻辑请求，首个 request 的 proposal 未闭合；ExecTool 将 `poll.finish_reason='max_runtime'` 格式化成普通错误字符串后，摘要计作 `failed`。

refusal 修复只用 `before_execute_tools` 观测到的 `_dispatched` 集合建立执行批次，再校验该批次与 event/result 的对齐；所有 proposal 仍按 `request_id` 与 iteration 跟踪。每轮结束时，对该 iteration 所有响应中的未分派提议补一个 `not_dispatched` 终态，理由区分最终响应不允许执行和 Runner 过滤的提议；缺少实际 dispatch、start 或 terminal 的情况仍会令摘要报告 trace issue。

同轮多请求的修复位于适配层：`ObservedScriptedProvider` 保存 `model_call_id -> runner_iteration`，hook 逐个处理该轮所有 `tool_proposed` 记录，而不只查最后一个响应。malformed 的首个提议按原请求 ID 归档为 `runner_filtered_call`；不修改 Runner 的恢复请求、工具执行或停止策略。

timeout 元数据扩展是适配器单独读取文本无法准确修复的原因：`ToolResult` 之前只有 `is_error`；`ExecSession` 的 `_SessionPoll` 已有结构化 `finish_reason` 与 `timed_out`，但 `ExecTool`／`ExecSessionTool` 只把格式化字符串返回。当前改动添加 `error_kind: Literal["timeout"] | None`，仅在 `poll.timed_out` 时赋值，并让 `ToolRegistry.execute` 的错误重包装保留该字段；trace hook 优先读取明确的异常类型或该显式标签，不扫描错误文本。普通 `ToolResult.error(...)` 的默认行为不变，普通错误仍为 `failed`，未观测的执行结果仍归 `unknown`。

回归测试在同一回归命令中实际运行 `python -c "import time; time.sleep(3)"` 并设置 `max_runtime=1`，同时让 `ReadFileTool` 返回真实文件不存在错误；断言 timeout=1、failed=1、unknown=0，且两条终态都带正确 `tool_call_id`。另外对现有 `tests/tools/test_exec_session_timeout.py` 增加结构化 timeout 断言并重跑，结果 `3 passed in 3.93s`；trace 定向回归为 `4 passed in 3.92s`。当前只验证 nanobot 的 shell `max_runtime` 路径及默认普通工具错误；没有声称所有外部工具／MCP 服务都会提供 timeout metadata，未提供明确类别的错误继续记为 `failed`，未到达终态的已启动调用保留 `unknown`。所有正式 eval 计数保持 0、真实模型成功率保持 N/A。
