# 功能对比清理分析 — 对照主流开源 Agent（2026-09-13）

> 背景：对照 Claude Code / OpenCode / aider / OpenHands / SWE-agent / smolagents 等主流开源
> agent 的功能设计，识别本项目"主流没有对应物、属于过度设计"的部分并清理。
> 原则：**落盘物只保留 resume/回放/计费所需的最小数据集**，可观测性走事件流按需呈现。

## 一、本轮已执行的清理

### 1. 删除 daemon 级 trace 子系统（~800 行 + CLI）

所有主流项目都**没有**"旁路全量请求/响应日志"这种东西：

- Claude Code：只落会话 transcript JSONL（服务于 `--resume`），LLM 流量默认不落盘，
  调试靠 `--debug` flag 或外部抓包代理
- OpenCode：LLM 消息 part 边到边写盘，但那**就是**会话记录/UI 数据源，只有一份，无第二条旁路
- OpenHands / SWE-agent：事件流 / `.traj` 就是运行时数据结构本身，不是旁路审计文件

已删除：`core/trace/`（TraceWriter/TraceRecord/TracingProvider）、app/socket_server/
ipc_broadcaster/runner/config 里的全部接线、`[trace]` 配置节与 `KAMA_TRACE_*` 环境变量、
`kama trace` 命令（连带 `--raw/--follow/--layer` 这类过滤面）。eval 框架的 payload 证据收集
（T3）迁至 `evals/kama_eval/payload_trace.py`——评测基建归评测层，agent 核心零感知。

### 2. 以 token 消耗统计替代其观测价值

各项目的实际做法是同一套最小模式（无人为此建独立子系统）：

- 数据源只有一处：LLM 响应自带 usage 字段，收到即累计（OpenCode 在 finish-step 取 chunk usage；
  aider 每轮回复后直接打印本轮 in/out tokens 与成本）
- 展示一行式：aider 式"每轮一行"最贴个人开发直觉；Claude Code 式 `/cost` 按需查询是另一极

已实现（约 40 行，无新命令无新 flag）：

- `RunFinishedEvent` 新增 `input_tokens / output_tokens / cache_read_input_tokens /
  cache_creation_input_tokens` 汇总字段（runner 订阅 `llm.usage` 累加，run 结束即退订）
- `kama run` 控制台每步一行 `[llm] in 214 (+2944 cached) / out 69`，结束行
  `[run] success 7 steps 7.4s tokens: 3715 in (+17408 cached) / 637 out`
- 用量口径注记：事件保留 provider 返回的 token 分类。评测累计 token 上限会按其
  配置纳入缓存类别；上下文占用与计费仍分别遵循 provider 契约，token 数不直接代表金额。

## 二、保留判定（主流有对应物，不是过度设计）

| 功能 | 主流对应物 | 判定 |
|---|---|---|
| task_plan/task_update/task_list/task_get | Claude Code Task* 四件套、OpenCode todo 工具 | 保留 |
| spawn_agent（一次 dispatch / 两层嵌套上限） | Claude Code Agent、OpenCode task，同样限制递归 | 保留 |
| checkpoints/rewind（git 快照回退） | Claude Code /rewind、OpenCode `git write-tree`——连实现方式都相同 | 保留 |
| auto-compact（阈值 0.8） | Claude Code ~0.92、OpenCode 0.9 | 保留（阈值可上调对齐 0.9，可选） |
| permissions ask/auto + workspace 边界 | Claude Code 权限模式；完整 sandbox 另行评估 | 保留；sandbox 载体暂不接入 |
| MCP client / session resume / act-verify 注入 / RepetitionGuard | 均有同类物（system-reminder、hooks、doom-loop） | 保留 |

## 三、后续清理候选（本轮不动，建议下个里程碑评估）

1. **常驻 daemon 生命周期（弱化）**：OpenCode 是唯一双进程者，但 server 随 TUI 启停
   （TUI 退出即 server.stop）；Claude Code/aider 单进程。KamaClaude 的
   `core start/stop/status` 子命令 + pid 文件 + 独立启动日志是为常驻形态服务的，
   若改为"陪跑"生命周期可整体移除（Windows 下 DETACHED_PROCESS/_disown 那套也随之消失）。
   影响：CLI/TUI 启动路径、`test_cli_core_lifecycle.py`。
2. **note_save（收编而非删除）**：主流无 note 工具，持久记忆靠约定文件（CLAUDE.md/AGENTS.md）
   + 普通 edit。但 KamaClaude 的 note 与 long_task_discipline/session_end_ritual、resume 交接、
   eval LH01/LH02 用例交织，直接删除会连带破坏长任务能力——建议改为"note 写入约定文件
   （workspace/.kama/notes.md）+ 现有 context.md 装载机制读它"，工具面可收敛。
3. **eval 框架独立化**：主流 benchmark/eval 都在独立仓库或目录（aider benchmark、OpenHands eval
   harness）。KamaEval 已在 `evals/` 独立目录且核心 0 diff，形态可接受；若未来做对外发布再拆仓。

## 四、验证

- ruff（src/tests/scripts）/ mypy：0 issue
- 单测 368 + 集成 7 + KamaEval 自测 336：全绿
- 真跑冒烟（DeepSeek，sandbox 载体，历史记录）：7 步 success，token 行逐项相加与汇总吻合；
  该载体已在 Phase 6 撤出正式 runtime 权限模式，当前不作为正式安全能力验收

## 来源（调研要点）

- Claude Code：[Tools](https://code.claude.com/docs/en/tools)、[Sessions](https://code.claude.com/docs/en/sessions)、[Checkpointing](https://code.claude.com/docs/en/checkpointing)、[Data usage](https://code.claude.com/docs/en/data-usage)
- OpenCode：[Server](https://opencode.ai/docs/server/)、[CLI](https://opencode.ai/docs/cli/)、[ internals 深度解析](https://cefboud.com/posts/coding-agents-internals-opencode-deepdive/)
- aider：[Edit formats](https://aider.chat/docs/more/edit-formats.html)、[Token limits](https://aider.chat/docs/troubleshooting/token-limits.html)
- OpenHands/SWE-agent：[Architecture](https://github.com/OpenHands/OpenHands/blob/main/docs/architecture.md)、[Trajectories](https://swe-agent.com/latest/usage/trajectories)
