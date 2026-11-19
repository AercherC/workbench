# 环境、评估数据与可观测性核对

> 历史参考，非执行计划。Docker 路线已取消；本文的命令、旧授权、预算和当时状态只用于解释历史结果，不得据此启动服务、运行批次或安排验收。当前范围见 [learning/README](../../README.md#当前范围)。

日期：2026-10-22。源码：`130f4edefebdd6e0191fd9f97da930169912dce5`。本轮根据用户要求核对真实进展、阅读源码与一手资料，并运行必要的离线观测能力测试；没有启动模型、外部观测服务、评测批次、sandbox 或其他 Agent。

## 当前到底完成了什么

| 项目 | 实际状态 | 证据／限制 |
| --- | --- | --- |
| 本地 Python 开发环境 | 已完成 | 项目 .venv、editable 安装、仓库外导入探针、pip check；见 README 上一轮记录 |
| 代表性 Runner 测试 | 已实际运行 | 3 个上游定向用例通过，1 个学习示例修正 EOF 预期后通过；首次失败日志保留 |
| 离线工具闭环 | 已实际运行并保存轨迹 | 修正后那一次运行：2 次模拟 provider 请求、1 次真实 read_file，终态 completed；不构成模型任务成功率 |
| 本轮观测能力测试 | 已实际运行 | 5 passed in 0.33s，包含参数化的 stream / 非 stream observer 测试 |
| gateway／渠道／后台任务部署 | 未开展 | 不能将 .venv 安装等同于服务部署 |
| 真实模型／多个 Agent 或模型配置对比 | 未开展 | 真实 trial 启动数为 0；没有各 Agent 排名或对照结果 |
| 真实工具成功率、修复任务完成率、恢复率 | 尚无数据，N/A | 题本未冻结、没有外部 grader 运行；不能填写 0% 或用测试通过数替代 |
| Langfuse | 未安装／未验证接入 | 本轮 `find_spec('langfuse')` 返回 False，没有创建外部 trace |
| 进程隔离 sandbox | 未部署／未验证 | 只有此前的 Docker CLI 等命令探测 |

已有记录位于 `D:\code\nanobot-runs\p0-p1-20261022`。本轮新证据为 `D:\code\nanobot-runs\observability-audit-20261022\targeted-tests.log`。pytest 的运行耗时包含测试设施，不能用作真实 Agent 的任务耗时指标。

## 项目已有的观测面

| 能力 | 实际入口 | 可以看什么 | 不能据此直接声称什么 |
| --- | --- | --- | --- |
| Runner hooks | `nanobot/agent/hook.py`，AgentHook / AgentHookContext / AgentRunHookContext | run 前后与 finally、每轮消息／响应／usage、工具批次、单工具实际执行前后及错误、停止原因 | 没有自动把所有数据变成统一的持久化评测 trace |
| SDK 流事件 | `nanobot/sdk/streaming.py`，SDK hook；`docs/python-sdk.md` | tool.started / completed / failed、tool_call_id、参数、轮次、运行结果 | started 不保证工具实现已经开始；completed 不保证业务任务完成 |
| 进度与工具结果 | `nanobot/agent/progress_hook.py`、`nanobot/utils/progress_events.py` | 关联调用 ID 的开始／结束／错误 payload，真实工具结果与错误说明 | 终端摘要、最多 200 字符的参数日志不能替代完整结构化轨迹 |
| 压缩／恢复／重试事件 | `nanobot/events.py`，EventSink | ContextCompactionEvent 阶段、RetryStatusEvent 尝试次数、RecoveryStateEvent 状态 | 事件存在不等于所有入口均已订阅并可靠落盘 |
| 最终执行结果 | `nanobot/agent/runner.py::AgentRunResult`，SDK RunResult | messages、工具事件、usage、round_usages、stop_reason、error 等；SDK 暴露范围以其类型为准 | 不能把 completed 当作独立验收 pass |
| 模型调用 observer | `nanobot/providers/base.py::set_llm_call_observer` | nanobot 重试管理层可见的每次 provider 尝试、耗时、错误、模型与用量 | 不能保证观察所有 SDK／HTTP 内部物理重试；也不是完整任务关联记录 |
| 用量持久化 | `nanobot/llm_usage/models.py`、`service.py`、`store.py` | gateway 装配 observer 后保存到数据目录的 llm_usage.sqlite3；reported / estimated 等用量 | LLMCallRecord 刻意不存 prompt、response、工具内容或 session ID，只保留粗粒度来源，无法单独恢复每题 trace |
| WebUI 历史 trace | `nanobot/webui/transcript.py::build_webui_trace_detail_response` | 从持久化展示历史解析活动组详情 | UI 投影不是每次 provider 请求精确输入的证据；本项目尚未启动 WebUI 验证 |
| 可选 Langfuse | `docs/guides/configure-langfuse-observability.md`、对应 provider 实现 | 当前 nanobot 支持的 OpenAI-compatible 客户端路径和 Codex OAuth 路径可记录模型生成 | 不应推定所有原生 provider 均覆盖，也不自动补齐工具执行跨度、整题评分或完整 Agent 树 |

独立 Runner 示例如果直接传模拟 provider 并重写 chat_stream_with_retry，会绕过 LLMProvider 的重试／observer 路径；不能因为返回 AgentRunResult，就假定已经向用量数据库写入记录。gateway 在 `cli/gateway_runtime.py` 为 provider snapshot 绑定默认 observer，独立调用则要确认自己的装配。

## 针对性改进最需要注意的四个缺口

1. **提议调用、获准执行与实际执行不是同一件事。** SDKStreamHook.before_execute_tools 在 prepare_call 之前发出 tool.started；未知工具、参数错误或重复查询拦截可以在实际执行前返回。反过来，单工具 before_execute_tool 位于校验之后，只监听它会漏掉执行前拒绝。应该把提议及拒绝结果与实际启动／完成分别记录，再按 tool_call_id 对齐；取消或缺失终态保留 unknown。
2. **治理前历史不等于模型实际上下文。** Runner 先调用 before_iteration，再经 ContextGovernor 和 provider 状态处理准备请求。最终 result.messages 也可能保留已被压缩的原始内容。如果要研究“模型是否忘记错误结果”，需在实际 provider 请求边界核对治理后输入；仅打印 hook.messages 不足。provider 还可能继续做协议转换，应用边界与 wire payload 要明确区分。
3. **一次主循环轮次不等于一次 provider 派发。** 重试、畸形调用恢复、收尾与摘要可增加请求；需分别记录 iteration、逻辑 model_call 与 provider attempt。当前用量 observer 可复用，但没有 trial/session 关联 ID，不能靠时间邻近把并发调用强行归到某一题。
4. **记录器成功与 Agent 成功必须分开。** CompositeHook 默认隔离并记录自定义 hook 异常，provider observer 也是 fail-open；Agent 继续完成不证明 trace 完整。评测侧需检查必要事件和最终记录是否齐全。这里是观测完整性检查，不是修改 Runner 控制策略。

可观测的是“给了什么输入、返回什么调用、宿主走了哪个分支、执行后有什么结果”；它能定位行为问题，但不能完整解释模型内部为什么做出选择，也不需要保存隐藏思维链。

## 指标怎样定义才有用

以下是后续拟采集的指标，不是已得到的成绩。当时以 run_outcome、grade_outcome、trial_validity 区分三类结果，不增加一个含义混杂的 success 字段。

| 指标 | 建议口径 | 解释 |
| --- | --- | --- |
| 调用请求结果分布 | 提议调用分别计合法、参数错误、未知工具、权限拒绝、重复拦截、实际执行 | 保留未执行的原因，避免只统计执行成功的调用 |
| 工具执行成功率 | 工具层判成功的次数 / 已实际启动执行的次数；同时列成功、失败、取消、超时、未知数量 | 未终结或未知不算成功；ToolResult.is_error 与异常是运行时信号，不是业务评分 |
| 修复任务验收通过率 | 独立 grader 判通过且遵守任务边界的有效 trial 数 / 有效 trial 总数 | 以保存的补丁与测试结果评分，不能让 Agent 自评完成 |
| 指定失败后的恢复成功率 | 出现该类失败并最终验收通过的 trial 数 / 出现该类失败的 trial 数 | 自然失败与注入失败分开；测试命令失败可以是有效反馈 |
| 错误宣告完成率 | 宣告完成但验收失败 / 宣告完成且有有效验收的 trial | 与 stop_reason=completed 分开 |
| 代价与约束 | 模型请求／尝试、工具次数、reported / estimated / unknown token、时长、停止原因 | 成功与失败 trial 都保留；费用需另有可核对的计价信息 |

为了不把模型行为、工具和环境混在一起，比较对象应是固定的“nanobot 版本 + 模型/provider + 提示词 + 工具集合 + 预算 + 环境”，而不是把 AgentLoop 与 AgentRunner 当成两个待排名 Agent。两者是同一个 Agent 的不同责任层。

## 结合一手资料的判断

[Anthropic 的 Agent 评估说明](https://www.anthropic.com/research/demystifying-evals-for-ai-agents) 区分 transcript（过程）和 outcome（最终环境状态），并将输入、运行、评分和聚合视作评测 harness 的职责。由此，本项目应该复用 hooks 采集过程，以独立测试检查补丁；只观察模型“完成了”的文本不够。

[Langfuse 集成文档](https://langfuse.com/integrations/model-providers/openai-py) 说明包装 SDK 能记录模型输入输出、延迟、错误与用量，并说明默认每个模型调用可以是独立 trace，额外上下文才把多个调用组合起来。[Agent Graphs 文档](https://langfuse.com/docs/observability/features/agent-graphs) 还要求适当的 observation 类型或框架集成。因此 nanobot 现有 generation 接入不能直接等同于完整 Agent／工具执行图；云端端点与本地工具执行跨度需要实际核验。

[Langfuse 评估概念](https://langfuse.com/docs/evaluation/core-concepts) 将质量判断作为由代码、人工或模型评估器产生的 score，可关联 trace／experiment。由此，“trace 页面能显示耗时和 token”与“已经计算仓库修复成功率”是两项工作。

对当前学习项目，直接可用的路径是先复用 hooks、事件和 provider 观测边界，输出按 trial 关联的本地 JSONL，再接外部 grader。只补当前缺少的精确请求快照、关联 ID、执行阶段与完整性信息，不必先部署 Langfuse 或改核心循环。Langfuse 可在需要可视化聚合时再接入；这是后续建议，本轮没有实施该记录器或安装服务。

## 本轮真实验证

```powershell
$env:PYTHONUTF8 = '1'
.\.venv\Scripts\python.exe -m pytest -q tests/agent/test_runner_hooks.py::test_runner_calls_run_level_hooks_on_success tests/agent/test_runner_progress_events.py::test_start_and_finish_events_emitted tests/providers/test_llm_usage_observer.py::test_observer_receives_every_retry_attempt tests/providers/test_llm_usage_observer.py::test_observer_estimates_missing_success_usage_without_storing_content
.\.venv\Scripts\python.exe -c "import importlib.util; print('langfuse_installed:', importlib.util.find_spec('langfuse') is not None)"
```

结果：`5 passed in 0.33s`；Langfuse 安装探针返回 False。五个测试实例是离线观测契约证据，不是五次真实模型 trial 或外部 Langfuse 端到端验收。没有配置凭据、调用模型、部署容器或新增 Agent。真实试验仍需先按既有约定确定模型、接入方式、固定题本和批次预算。

## 后续实施记录

以上“本轮没有实现记录器”描述的是当时的审计阶段。按随后新增授权，已在 [本地执行 trace 与离线汇总实现记录](TRACE_IMPLEMENTATION.md) 中完成学习适配层 JSONL、attempt／工具阶段关联、完整性核对和 scripted 离线 smoke；源码仍未修改，真实模型 trial 与正式 grader 仍未运行。
