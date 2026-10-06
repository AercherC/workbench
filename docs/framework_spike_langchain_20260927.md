# LangChain / LangGraph 隔离适配实验

日期：2026-09-27。目标是判断 `create_agent` 是否适合替换 KamaClaude 的部分自建 Agent 循环；本次不改生产源码、主依赖清单、冻结评测或评测结果，也不做真实模型调用或 Agent trial。

## 环境与复现

实现位于 [run_spike.py](../experiments/framework_spike_langchain/run_spike.py)。实验用脚本化 `BaseChatModel` 和只写临时目录的工具，所有四项场景均在本地运行。环境与直接依赖单独放在 [requirements.txt](../experiments/framework_spike_langchain/requirements.txt) 和 [requirements-lock.txt](../experiments/framework_spike_langchain/requirements-lock.txt)，没有改 `pyproject.toml` 或 `uv.lock`。

环境为 Python 3.13.2、pip 24.3.1、LangChain 1.4.2、LangChain Core 1.6.5、LangGraph 1.2.12、`langgraph-checkpoint-sqlite` 3.1.1、`langgraph-checkpoint` 4.2.0。声明的直接依赖为 2 个；完整环境锁有 43 个 distribution 条目（含 pip）。本机没有 `uv`，实际命令为：

```powershell
python -m venv experiments/framework_spike_langchain/.venv
.\experiments\framework_spike_langchain\.venv\Scripts\python.exe -m pip install 'langchain==1.4.2' 'langgraph-checkpoint-sqlite==3.1.1'
.\experiments\framework_spike_langchain\.venv\Scripts\python.exe experiments/framework_spike_langchain/run_spike.py
```

项目声明的 Python 3.12.13 也建立了独立环境并复跑同一脚本；四项结果与 Python 3.13 完全一致（工具循环 PASS、许可拒绝 PASS、写前恢复 PASS、工具副作用后恢复 NOT_EQUIVALENT）。这只确认实验样例在项目支持的 Python 版本上可复现，不代表生产迁移已完成。

## 实测结果

| 项目 | 结果 | 证据 |
| --- | --- | --- |
| 一轮工具调用、结果回填、结束顺序 | **PASS** | 消息顺序为 `HumanMessage → AIMessage(tool_call) → ToolMessage → AIMessage(final)`；事件顺序为模型开始/结束、工具开始/结束、模型开始/结束；副作用一次。 |
| 写工具许可拦截与拒绝 | **PASS** | `HumanInTheLoopMiddleware` 在写工具运行前暂停；以 `reject` 恢复后得到错误态 `ToolMessage`，写入尝试为 0。 |
| 写前持久 checkpoint 恢复 | **PASS** | 中断时关闭 SQLite 连接和旧图实例，再以相同 `thread_id` 重开数据库和图；批准后写入一次并完成。 |
| 任意中断点与本项目恢复等价性 | **NOT_EQUIVALENT** | 另做工具副作用后、工具节点结果 checkpoint 前的模拟进程崩溃。SQLite 中最新状态仍指向 `tools` 节点；恢复重放后副作用计数为 2。 |
| Usage 与事件映射 | **PASS（需要适配层）** | `AIMessage.usage_metadata` 可携带输入、输出、`cache_read`、`cache_creation`；离线映射总量为未缓存输入 19、输出 7、缓存读 3、缓存写 1。`astream_events` 提供可排序的模型/工具事件；调用者可通过 `metadata.run_id` 注入运行 ID。 |

最后一项不是即插即用：LangChain 不自动发出 KamaClaude 的 `llm.usage`、`step.finished`、`run.finished` 协议。工具开始事件没有直接暴露 `tool_use_id`，需要从模型工具调用与结束态 `ToolMessage` 关联；事件也不自带项目要求的耗时、失败分类、运行终态和取消语义。缓存分项受具体 provider 支持情况影响；若缺失，不能把缺字段当成真实的零缓存。`context_pct` 还需应用提供模型上下文窗口。

失败边界与项目当前实现有实质差异：KamaClaude 在工具调用前把 `ExecutionPhase.EXECUTING` 落盘，恢复遇到该阶段会以 `execution_outcome_unknown` 失败并避免重放；这避免重复副作用，但无法证明外部操作究竟成功与否。[loop.py](../src/kama_claude/core/loop.py)、[runner.py](../src/kama_claude/core/runner.py)、[run_state.py](../src/kama_claude/core/run_state.py)、[permissions/manager.py](../src/kama_claude/core/permissions/manager.py)、[events.py](../src/kama_claude/core/bus/events.py) 与相应单测定义了当前工具、许可、阶段恢复和观测契约。LangGraph 的检查点适合保存图状态和中断续跑，但默认不提供等同于这些细分阶段的工具副作用账本；写工具仍需幂等键、事务/outbox 或应用侧执行账本，才能控制工具重放。

## 适配成本与替换范围

`create_agent` 可以承接常见的模型—工具—结果循环；HITL 中间件可承接按工具名暂停、批准、编辑或拒绝。SQLite saver 让暂停状态能跨图实例恢复。这些部分可减少普通 loop 与基础审批样板。

需要继续自建或加适配层的部分：KamaClaude 的策略求值和 workspace 限制、权限请求生命周期与 UI 事件、工具前置校验/超时/重试/结果截断、阶段级恢复和未知副作用处理、会话/workspace/context 与压缩、取消和 run 生命周期、终态/评测事件协议、usage 与 context-window 口径。直接依赖只有两个，但锁定环境增加到 43 个 distribution；SQLite saver 也不替代上述领域状态。

文字对照（未安装、未实测）：

- [OpenHands SDK](https://docs.openhands.dev/sdk) 提供软件代理对话、事件持久化、动作确认/安全分析和指标跟踪，功能面比本次 `create_agent` 更接近完整 coding-agent SDK。
- [Pydantic AI 持久化](https://pydantic.dev/docs/ai/core-concepts/persistence/) 区分会话/步骤快照与运行中途崩溃恢复；其[持久执行](https://pydantic.dev/docs/ai/capabilities/durable_execution/overview/)通过 Temporal、DBOS 等执行后端承接耐久步骤，值得将来单独评估，但不是本次候选。
- [mini-SWE-agent 控制流](https://mini-swe-agent.com/latest/advanced/control_flow/)采用简洁的查询—执行—观察循环；其[交互模式](https://mini-swe-agent.com/latest/usage/mini/)支持 confirm/yolo/human，适合参考最小 coding-agent loop，不是通用 daemon 生命周期替代品。

## 迁移判断

LangChain 能减少普通工具循环与简单审批的胶水代码，但会新增较大的依赖面与协议适配；本次发现的节点级重放也与 KamaClaude 当前 fail-closed 的不确定副作用恢复策略不等价。没有运行真实模型或 HC02 对照，因此没有证据表明框架会减少 HC02 在第 26 次模型响应后才首次修改的额度消耗。框架只提供循环、工具与控制中间件，本身不保证模型更早决定修改，也不自动减少提示输入。

**建议：保留现状。** 暂不替换生产循环；若以后只针对基础 loop 做局部替换，应先补齐副作用幂等/账本策略和 KamaClaude 事件适配，再用同一模型、同一提示和冻结用例做对照。当前实验没有触碰 v1/v2/v3 冻结与评测产物。

## 官方资料

- LangChain [`create_agent`](https://reference.langchain.com/python/langchain/agents/factory/create_agent)、[Human-in-the-loop](https://docs.langchain.com/oss/python/langchain/human-in-the-loop)、[LangGraph persistence](https://docs.langchain.com/oss/python/langgraph/persistence)、[`UsageMetadata`](https://reference.langchain.com/python/langchain-core/messages/ai/UsageMetadata)。
- LangChain 的 usage 字段说明：[`cache_read`](https://reference.langchain.com/python/langchain-core/messages/ai/InputTokenDetails/cache_read) 与 [`cache_creation`](https://reference.langchain.com/python/langchain-core/messages/ai/InputTokenDetails/cache_creation)。
- OpenHands [持久化](https://docs.openhands.dev/sdk/guides/convo-persistence)、[安全与动作确认](https://docs.openhands.dev/sdk/guides/security)、[指标](https://docs.openhands.dev/sdk/guides/metrics)。
