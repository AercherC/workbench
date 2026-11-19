# 第一次离线 Agent 执行

> 历史参考，非执行计划。Docker 路线已取消；本文的命令、旧授权、预算和当时状态只用于解释历史结果，不得据此启动服务、运行批次或安排验收。当前范围见 [learning/README](../../README.md#当前范围)。

归档说明（2026-10-25）：本材料已合并或降为参考，不再独立维护。当前设计、步骤与测试合同以 [主文档](../../README.md) 为准，已执行结果以 [基线页](../../BASELINE.md) 为准。

对应源码：`130f4edefebdd6e0191fd9f97da930169912dce5`。本例用于理解控制流程，没有真实模型结果，也没有仓库修复成功率。

## 谁负责什么

`AgentLoop` 管“一次用户交互”：接收输入，确定会话与工作区，组织历史、系统提示和当前消息，配置 hooks，交给 Runner，保存结果并准备回复。`AgentRunner` 管“一次执行”：把消息和工具定义交给 provider，检查响应，执行允许的工具调用，把工具结果追加进消息，再请求下一轮，或结束执行。工具调用描述由模型生成，实际 Python 工具代码由宿主运行。

`AgentRunSpec` 是本次执行的输入契约，包含 runtime（provider、模型与生成设置）、消息／上下文构造器、工具注册表、轮数上限和 hooks。`AgentRunResult` 是输出，包含最终文字、消息、工具事件、用量及停止原因。它不是业务验收报告。

## 沿一条路径阅读

| 阶段 | 本地源码与符号 | 本例如何对应 |
| --- | --- | --- |
| 接收输入 | `nanobot/agent/loop.py::AgentLoop.process_direct` → `_process_message` | 普通直接调用会封装 InboundMessage，并用会话锁串行处理；本例直接进入 Runner，不启动渠道或完整 Loop |
| 构造上下文 | `loop.py::_build_turn`、`_run_turn`、`_run_agent_loop`；`nanobot/agent/context.py::ContextBuilder.build_transcript` | 正常路径将系统提示、历史和当前消息组成列表；本例由测试辅助函数提供一条 user 消息，省去会话／记忆 |
| 执行入口 | `nanobot/agent/runner.py::AgentRunner.run`、`_initial_transcript_and_compaction`、`_run_core` | 初始化消息和上下文治理状态，进入 `for iteration in range(spec.max_iterations)` |
| 请求 provider | `runner.py::_request_model`、`_prepare_model_request` | 治理上下文后，将 messages、工具 schema、模型、生成参数传给 `provider.chat_stream_with_retry`；本例替换该方法，返回固定响应 |
| 决定执行工具 | `nanobot/providers/base.py::LLMResponse.should_execute_tools`；`runner.py::_run_core` | 同时要求存在 tool_calls 且 finish_reason 是 `tool_calls`、`function_call` 或 `stop`；本例响应默认是 `stop`，但含调用，仍会执行工具 |
| 实际执行 | `nanobot/agent/tools/execution.py::execute_tool_calls`、`_execute_tool_call`；`registry.py::ToolRegistry.prepare_call`；`filesystem.py::ReadFileTool.execute` | 注册表查找工具、转换并校验参数；执行器调用真实工具的 execute，读取临时文件字节并生成带行号的文本 |
| 结果回灌 | `runner.py::_run_core` 工具分支 | 先追加含 tool_calls 的 assistant 消息，再追加 role=tool、相同 tool_call_id 和工具结果；`continue` 进入下一轮 |
| 结束 | `runner.py::_run_core` 最终回答分支与循环 else | 本例第二轮没有调用且回答非空，也没有注入／目标续跑，追加最终 assistant 消息后 `break`；stop_reason 为 completed |

## 本例的可观察事实

复用 `tests/agent/test_runner_file_reads.py::_tools`、`_read` 及其使用的 `tests/agent/runner_helpers.py::make_run_spec`。`_tools` 在 pytest 临时目录写入 `alpha\nbeta\n`，注册真实 `ReadFileTool`。`_read` 的 provider 是模拟对象：第一次固定请求 `read_file(path="data.txt")`，第二次固定回答 `done`。因此，最终文字并非真实模型理解了文件的证据；真实发生的是工具读取、结果关联及下一轮上下文回灌。

实际轨迹已由 `D:\code\nanobot-runs\p0-p1-20261022\offline-tool-cycle.log` 核对（修正示例漏写 EOF 尾注的首次断言后，1 passed）：

```text
iteration=0 request: [user: Read data.txt again.]
response: read_file({"path":"data.txt"}), id=learn-read-1, finish_reason=stop
host tool result: 1| alpha\n2| beta\n\n(End of file — 2 lines total)
iteration=1 request: [user, assistant(tool_calls[id=learn-read-1]), tool(tool_call_id=learn-read-1)]
response: done, tool_calls=[], finish_reason=stop
result: completed
```

`tool_call_id` 把某条工具结果与模型提出的那一次调用配对，不是工具名，也不是轮次。示例的 hook 记录每轮公开响应和工具结果；测试辅助函数用 deepcopy 保存每次 provider 输入，避免后续追加消息改变先前快照。完整输出同时列出最终消息和工具事件，不采集推理字段。

## 谁限制行动、谁决定停止

模型只能提出调用；宿主的 Runner、注册表、工具与安全策略决定能否执行。注册表拒绝未知工具或不合 schema 的参数；本例只注册 read_file。工具执行器会把一般异常／工具错误转换为观察结果，供后续模型处理，取消异常则继续向上传播。工具出错通常不自动代表整次任务必须停止。

本例 `max_iterations=2`，默认串行执行工具，一个主循环轮次可包含一批调用。这里两轮恰好对应两次模拟 provider 请求，但这不是通用等式：默认轮数耗尽后还可请求一次 `tools=None` 的收尾，空响应恢复和 provider 内部重试也可能增加请求。上游 `test_runner_uses_no_tools_finalization_after_max_iterations` 明确检查 2 轮工具执行、3 次 provider 请求，最终仍标为 max_iterations。

`max_tool_result_chars` 控制回灌结果的大小；上下文治理会为输出预留空间并处理过大上下文。`max_tokens` 是传给 provider 的生成参数，不能直接当作整次任务硬 token 预算。completed 表示 Runner 正常得到终态回答，不表示补丁已通过独立测试。其他相关分支有 error、empty_final_response、max_iterations；取消沿 CancelledError 传播，不保证得到普通 AgentRunResult。

本例未配置进程隔离，也未测试越界访问；上游辅助函数创建的 ReadFileTool 未启用工作区限制。只注册一个读取工具和在临时目录运行，并不等于 sandbox。具体的预算、安全、持久化与恢复能力留到后续按证据盘点。

## 只补本例需要的 Python 基础

`async def` 定义协程，调用后需 await 才会推进执行。Runner 用 await 等待 provider 和工具完成，期间可让其他协程运行；这不等于工具自动并发，也不等于每个底层动作都是异步 I/O。本例 ReadFileTool 内部的 `read_bytes()` 是同步读取；工具批处理只有启用并发且符合批次约束时才会使用 gather。`continue` 进入下一轮请求，`break` 在最终回答后退出；Python 的 `for ... else` 在没有 break 而耗尽轮数时进入预算收尾分支。

## 复跑

从 `D:\code\nanobot` 执行以下 PowerShell 命令，输出每轮输入／响应、tool_call_id、工具返回、最终消息及停止原因。显式添加 tests 到 PYTHONPATH 是为了导入上游测试辅助函数；这是学习脚本，不是独立发布的运行入口。

```powershell
$env:PYTHONPATH = (Join-Path (Get-Location) 'tests')
$env:PYTHONUTF8 = '1'
.\.venv\Scripts\python.exe -m pytest -q -s learning/offline_tool_cycle.py
```

根 `conftest.py` 的自动 fixture 禁用 tokenizer 预热下载，并将可写运行时存储指向 pytest 临时目录。模拟 provider 不发送模型网络请求。依赖安装需要下载软件包，与离线执行示例分开记录。

## 理解练习

不运行、不修改代码，先预测：把本例的 max_iterations 从 2 改成 1，并设置 finalize_on_max_iterations=False，其他条件不变。工具会执行几次？provider 会被请求几次？最终消息中是否有工具结果？stop_reason 是什么？请沿一次 continue 和循环 else，用自己的话解释。

学习者尚未作答；本轮运行和阅读不代表已经掌握上述概念。
