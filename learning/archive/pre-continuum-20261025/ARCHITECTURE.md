# nanobot 执行、记忆与边界

> 历史参考，非执行计划。Docker 路线已取消；本文的命令、旧授权、预算和当时状态只用于解释历史结果，不得据此启动服务、运行批次或安排验收。当前范围见 [learning/README](../../README.md#当前范围)。

归档说明（2026-10-25）：本材料已合并或降为参考，不再独立维护。当前设计、步骤与测试合同以 [主文档](../../README.md) 为准，已执行结果以 [基线页](../../BASELINE.md) 为准。

源码基线：`130f4edefebdd6e0191fd9f97da930169912dce5`。以下默认值来自当前源码，不代表读取了用户配置，也不代表真实模型或 sandbox 已验证。本轮只阅读源码、制作图与说明，没有运行模型或修改核心实现。

## 从输入到结束

```mermaid
flowchart TD
  U[用户输入] --> E[渠道转成 InboundMessage / process_direct]
  E --> L[AgentLoop：会话路由、会话锁、工作区]
  L --> R[恢复会话、检查命令、构造本轮上下文]
  S[(该 session 的历史与摘要)] --> R
  M[(工作区共享的 SOUL / USER / MEMORY / skills)] --> R
  R --> A[AgentRunner：进入有界主循环]
  A --> B{还有主循环轮数？}
  B -->|有| C[治理消息、工具结果与上下文大小]
  C --> P[Provider 请求：messages + tools + 生成参数]
  P --> D{响应是否包含可执行工具调用？}
  D -->|有| T[注册表查找、参数校验、工具策略检查]
  T --> X[宿主执行工具；可并发的工具才分批并发]
  X --> O[结果或一般工具错误写成 tool 消息；关联 tool_call_id]
  O --> B
  D -->|没有| F{空答、截断、错误或正常文字？}
  F -->|可恢复的空答 / 截断| B
  F -->|非空回答| I{新输入或持续目标要求继续？}
  I -->|是| B
  I -->|否| Z[completed]
  F -->|错误或恢复后仍无回答| Q[error / empty_final_response]
  B -->|耗尽| V[可选：无工具收尾；max_iterations]
  Z --> W[AgentLoop：保存历史与摘要，准备回复]
  Q --> W
  V --> G{持续目标允许下一段执行？}
  G -->|是| R
  G -->|否| W
  W --> Y[用户收到回复及运行结果]
  K[用户取消 / 运行时取消] -.-> N[取消传播并清理所属任务与执行会话]
```

取消可以发生在等待 provider、执行工具和其他 await 边界，不是只在图中的某个固定步骤检查。工具一般错误会回灌并继续；权限拒绝仍需遵守对应工具策略。未知工具／无效参数在执行前返回错误观察。恢复路径仍受轮数控制，但恢复内部、provider 重试、摘要和收尾可以增加模型请求数。

AgentLoop 的常驻 `run()` 接收消息并调度会话任务；AgentRunner 的 `run()` 完成一次模型／工具执行。两者名字都有 loop/run，但不是同一个循环。同一会话的正常执行串行化，执行期间的新消息可排队并在 Runner 请求边界注入；不同会话可以并发推进，不意味着它们的工作区文件互相隔离。

入口链：`loop.py::process_direct` → `_process_message` → restore / compact / command / build / run / save / respond；其中 `_build_turn` 准备 TranscriptInput，`_run_turn` → `_run_agent_loop` 创建 AgentRunSpec 并调用 Runner。ContextBuilder.build_transcript 组装系统提示、历史和本次输入，Runner._request_model 调用 provider.chat_stream_with_retry。

## LLM 是否先思考再执行

实现没有一个强制独立运行的“分析完成 → 执行”阶段。LLM 接收上下文和工具 schema，返回文字、结构化工具调用或错误等响应；某些 provider 还返回 reasoning 字段，Runner 可以转发这些公开返回的内容，但不以获得模型隐藏思维链作为执行条件。流式输出期间显示“思考中”也不能证明宿主已经开始执行工具。

本地工具一般在 provider 这一轮返回 LLMResponse 后执行。判断条件是 `has_tool_calls` 且 `finish_reason` 属于 `tool_calls`、`function_call`、`stop`。所以 finish_reason=stop 本身不意味着整个 Agent 结束。`refusal`、`content_filter`、`error` 下携带的调用不会走正常本地工具执行分支。工具名和参数也必须经注册表校验；这与模型是否写出“我要调用工具”这样的文字无关。provider 自带的 hosted tools 由 provider 服务执行，与这里的本地工具分支不同。

停止由 Runner 的控制流决定：正常非空回答、无可执行调用且没有需要继续的输入时可 completed；空答有有界恢复，耗尽后 empty_final_response；模型错误可 error；主循环耗尽为 max_iterations；取消沿 CancelledError 向上传播。refusal/content_filter 会阻止正常的目标自动续跑，带非空拒绝文字的响应仍可能记录为 completed。completed 是运行终态，修复是否成功还需要独立测试／grader。

## 上下文、摘要和长期记忆

```mermaid
flowchart LR
  A[(会话 A：历史 + 摘要 A)] --> CA[A 的本轮上下文]
  B[(会话 B：历史 + 摘要 B)] --> CB[B 的本轮上下文]
  M[(同一 Agent 工作区：SOUL.md / USER.md / MEMORY.md / skills)] --> CA
  M --> CB
  H[被归档的会话内容] --> J[(memory/history.jsonl：带 session_key 的记录)]
  J --> D[Dream：如启用，由调度器整理]
  D --> M
```

当前上下文是本次请求实际发给模型的消息和工具定义，不是全部数据库内容。会话历史按 session key 存储，默认入站键形如 `channel:chat_id`，可被调用方覆盖；启用 unified_session 可让多个渠道使用统一会话。原始模型历史与面向 UI 的展示历史是不同投影，由 SessionState 管理。摘要 checkpoint 让后续请求跳过已归档前缀，原始历史仍保留用于回查，不能把“压缩上下文”理解为删除所有原始记录。

同一 Agent 工作区下，SOUL.md、USER.md、memory/MEMORY.md 和自定义 skills 是共享状态；项目 AGENTS.md 和工具相对路径来自有效项目工作区。默认不会在每次请求中拼入其他 session 的全部聊天记录，但长期记忆或主动会话检索可能带来跨会话信息。session key 不构成用户／租户隔离，也不会隔离共享文件和工具副作用。

请求前，ContextGovernor 清理消息结构、处理工具结果并检查输入预算。预算公式为 `context_window_tokens - max_tokens - 1024`；按默认值是 `200000 - 8192 - 1024 = 190784`。计数会利用可匹配的服务端用量或 provider 状态，无法使用时本地估计，不能把它当作准确账单。

压缩将旧的已接收前缀 H 与尚未处理的增量 delta 分开：总结 H 与此前摘要，重建系统前缀和新摘要，再保留 delta（如新用户输入或刚产生的工具结果）。不是固定丢掉最早 N 条。若 provider 支持且存在适用的原生会话状态，可先由 provider 压缩；否则使用本地摘要路径。压缩后仍放不下，或无法得到可用替代摘要，就抛出 ContextWindowExceededError，不保证任何大输入都可处理。

摘要由 Consolidator / MemoryArchiver 组织，通常会产生额外 provider 请求；摘要请求不执行其返回的普通工具调用，而是要求收尾，失败时可退回受限的原文 checkpoint。非临时运行的归档可写入 history.jsonl。即时摘要不等于立即重写 MEMORY.md；Dream 是后续整理长期记忆的另一条路径。源码默认 Dream 启用、每 2 小时调度，但本学习环境没有启动 gateway 或调度器。

另有空闲会话压缩：配置路径默认空闲 15 分钟、扫描间隔 60 秒，由运行中的 Loop 检查并安排；0 分钟表示关闭。它压缩会话上下文，不是删除会话的 TTL。直接构造 AgentLoop 的默认参数和从配置构造的默认值有差别，不能假定只调用 process_direct 就启动空闲扫描。

过大的普通工具结果可落盘并在上下文中留下引用；没有可持久化工作区时可截断。read_file 为避免“落盘再读取再落盘”循环而豁免通用落盘，使用自身读取上限。因此 `max_tool_result_chars` 不是所有工具所有输出的统一硬上限。

## 默认限制的真实含义

| 层次／配置 | 当前源码默认值 | 限制范围与例外 |
| --- | --- | --- |
| agents.defaults.maxToolIterations | 200 | 传入 Runner.max_iterations，限制一次主循环的轮数；一轮可含多个调用；不是总工具次数或总模型请求数 |
| agents.defaults.maxTokens | 8192 | 单次生成的 provider 参数；不同 provider 的具体映射有差异，不是整项任务总 token 预算 |
| agents.defaults.contextWindowTokens | 200000 | 上下文预算配置；需匹配选定模型，不会扩展模型真实窗口；为输出和 1024 安全余量预留空间 |
| agents.defaults.maxToolResultChars | 16000 字符 | 普通工具结果的归一化／落盘阈值，存在引用和工具豁免；不是 token 数 |
| read_file | 默认 2000 行、128000 字符；拒绝超过 100 MiB 文件 | 文件工具自身的读取限制，与通用工具结果阈值不同 |
| tools.exec.maxRuntime | 3600 秒 | shell 命令硬运行时限；持续输出不延长；配置 0 可不设硬时限 |
| tools.exec.maxRuntimeLimit | 86400 秒 | 限制模型显式请求的命令运行时长 |
| tools.exec.idleTimeout / idleAction | 300 秒 / report | 默认报告输出静默，不等于 300 秒必杀；terminate 模式才按静默时限终止 |
| MCP server toolTimeout | 30 秒 | MCP 调用取消时限，不代表所有工具统一 30 秒 |
| providerRetryMode | standard | 标准瞬时错误重试有界；persistent 模式政策不同，不能以主循环轮数估算实际派发数 |
| 持续目标跨段续跑 | 最多 12 次内部续段 | 仅符合明确目标、活动状态、队列等条件时；一次用户可见任务可能跨多个 Runner 执行段 |
| 整项任务总 token／费用 | 普通 Runner 没有统一累计超限即停字段 | usage 是记录与估计；不能从“有用量统计”推断已经有费用硬封顶 |
| restrictToWorkspace / exec.sandbox | false / 空字符串 | 需显式启用适用策略；Windows 路径规则不等于进程隔离；本轮未验证 sandbox |

大多数执行限制属于工具自己的责任，不是 AgentRunner 对所有工具套同一个超时。安全策略还包括路径边界、shell 命令策略、网络 SSRF 防护和重复越界／重复外部查询处理；它们各自有生效条件，不是遇到任意工具错误就全局停止。已注册工具数和每轮工具调用数组也不能直接当作总行动预算。

## 源码定位

- `nanobot/agent/loop.py`：run、process_direct、_effective_session_key、_process_message、_build_turn、_run_turn、_run_agent_loop、_persist_turn。
- `nanobot/agent/runner.py`：AgentRunSpec、AgentRunResult、_run_core、_request_model、_try_drain_injections、_try_finalize_after_max_iterations、_record_request_usage。
- `nanobot/providers/base.py`：LLMResponse.should_execute_tools、CONTEXT_SAFETY_BUFFER、LLMProvider._run_with_retry。
- `nanobot/agent/tools/execution.py`：execute_tool_calls、_execute_tool_call、_partition_tool_batches；`registry.py`：prepare_call。
- `nanobot/agent/context.py`：build_system_prompt、_load_bootstrap_files、build_transcript。
- `nanobot/agent/context_governance.py`：ContextCompactionState、ContextGovernor.prepare_request、_compact_request_history、input_budget、normalize_tool_result。
- `nanobot/agent/memory.py`：MemoryStore、MemoryArchiver.archive、Consolidator.summarize_transcript、compact_idle_session；`nanobot/agent/autocompact.py`：空闲压缩调度。
- `nanobot/session/manager.py`：commit_summary_checkpoint、get_history；`nanobot/session/turn_continuation.py`：持续目标跨段续跑。
- `nanobot/config/schema.py`、`nanobot/agent/tools/shell_config.py`：本表默认值。默认配置值可被模型预设、调用参数或实际配置覆盖。

## 图件状态

本文件的 Mermaid 图是本轮交付。Archify HTML 候选通过了 9 项基础图件检查，但 showcase 桌面可读性检查仍发现缩放后副标题小于 6px；达到限定的修正次数后停止，未生成或宣称通过验收的 HTML。未进行该 HTML 的浏览器或视觉验收，候选留在仓库外实验目录用于核对失败原因。未运行真实模型或重新执行与文档无关的 Runner 测试；上一轮测试证据只适用于上一轮已记录的行为。
