# 已有控制机制与单任务执行环境

> 历史参考，非执行计划。Docker 路线已取消；本文的命令、旧授权、预算和当时状态只用于解释历史结果，不得据此启动服务、运行批次或安排验收。当前范围见 [learning/README](../../README.md#当前范围)。

归档说明（2026-10-25）：本材料已合并或降为参考，不再独立维护。当前设计、步骤与测试合同以 [主文档](../../README.md) 为准，已执行结果以 [基线页](../../BASELINE.md) 为准。

当前说明（2026-10-25）：以下保留环境接入时的历史过程；真实修复基线现已完成，见 [BASELINE.md](../../BASELINE.md)。task-docker-v2 仍是单次评测环境，不具备产品任务持久恢复／审批能力；该路线现已取消，当前范围见 [README](../../README.md#当前范围)。

日期：2026-10-23；源码基线 `130f4edefebdd6e0191fd9f97da930169912dce5`。题本 `real-bugs-v2`、记录合同 `real-bugs-outcome-time-v1` 不变；新执行条件为 `task-docker-v2`。本轮只改 `learning/`，不改 Runner、provider、gateway 策略或客户端。真实模型 `N_plan=N_attempt=N_valid=N_pass=0`，真实成功率/token/费用 N/A。

2026-10-24 修订：task-docker-v2 修正命令时限归因：容器 worker 在 shell 启动后拥有命令 timeout；已确认 command_time_limit 且清理成功时直接记有效 fail（runtime_error、tests=not_run），写 repository_acceptance=fail，不伪造 pytest 输出。Docker 控制等待/启动/通信故障仍 invalid；清理失败优先 invalid；外层 Agent 预算/取消合同不变。单项 SDK + Langfuse/API 实测为 1 attempt/1 valid/0 pass/0 invalid、2 个合成模型 span、1 个 failed 工具 span；真实模型计数仍全 0，成功率/token/费用 N/A。新证据见 [命令时限修复报告](D:/code/nanobot-runs/agent-command-timeout-fix-20261023/REPORT.md)；v1 正常隔离/单题 pass 证据继续沿用，v1 将命令超时记 invalid 的结果不适用于新条件。

## 现有能力盘点

下表的“测试”指已阅读的现有断言，不声称本轮重新运行全部上游测试。“既有观察”沿用原证据身份；“本轮”来自容器工具和 scripted SDK 的真实执行。所有模型响应都是预设，没有真实模型解题结果。

| 能力 | 所有者／源码符号 | 已有测试／可复用观察 | 已证实范围与实际缺口 |
| --- | --- | --- | --- |
| SDK → 会话 → Runner | `nanobot.py::Nanobot.from_config/run_streamed`、`sdk/streaming.py::RunStream`、`agent/loop.py::_run_turn/_run_agent_loop`、`agent/runner.py::AgentRunSpec/run/_run_core` | `tests/test_sdk_streaming.py::test_close_preserves_events_when_queue_is_full`；P0/P1 真实 read_file 回灌；本轮 SDK 冒烟 | Loop 组织上下文、会话和 hooks，Runner 决定模型/工具轮次；SDK 消费事件，不拥有任务进程隔离。`ephemeral=True` 使用不持久化的 SessionPolicy；本评测未提供跨进程恢复。 |
| 迭代／逻辑请求上限 | `runner.py::_run_core/_request_model/_try_finalize_after_max_iterations`；`providers/base.py::_run_with_retry` | `test_runner_uses_no_tools_finalization_after_max_iterations` 检查两轮工具与三次 provider 请求；`test_runner_accounts_for_malformed_retry_and_no_tools_recovery` | `max_iterations` 只限主循环；无工具收尾、空回答收尾、畸形调用恢复可额外请求，provider 内部重试还可增加 HTTP 尝试。standard 与 persistent 的重试边界不同，没有通用“总 HTTP 请求硬上限”。本评测 real 配置 40 轮，offline 4 轮，未运行 real。 |
| token／费用计量 | `runner.py::_record_request_usage/_usage_or_estimate`、`llm_usage/types.py::LLMUsage`、`llm_usage/service.py`；评测 `langfuse_eval.py::_RealBudget` | `test_runner_accumulates_usage_and_preserves_cache_reads`、`test_usage_or_estimate_counts_error_without_estimating_tokens`；既有 unknown/预算证据；本轮 4 个合成请求对账 | usage 可为 reported/estimated/mixed/unknown；生成 `max_tokens` 不是整任务 token/费用硬限额。批次在 trial 间检查预算，未知用量停止后续，仍可能有在途超额。逻辑 request_count 不能证明每次底层 HTTP 重试都已计量；真实重试与 span 对账尚无实测。 |
| 参数拒绝与权限 | `tools/registry.py::prepare_call/execute`、`base.py::Schema`、`filesystem.py`、`path_utils.py`、`shell.py::_prepare_command/_guard_command` | `test_runner_rejects_openai_compat_invalid_arguments_without_executing`、`test_runner_rejects_near_miss_tool_name_without_executing`；旧联调 read_file 缺参失败；本轮 registry 拒绝 exec_session，路径逃逸/软链接拒绝 | schema/路径 guard 是应用约束，不能约束任意宿主 Python 或 shell 的后续文件访问。本轮整体替换评测 registry，容器文件 worker 在解析链接后限 /work；不声称改变全局原生工具。 |
| 命令退出与后台会话 | `tools/shell.py::ExecTool.execute/_execute_session`、`tools/exec_session.py::ExecSessionManager/ExecSessionTool` | `test_wait_timeout_leaves_stdin_gated_work_alive`、`test_exec_session_wait_cancellation_does_not_kill_process_tree`；本轮后台 sleep 正常返回后仍见于 Docker top | 原生 yield/wait 可以先返回活跃 session，tool.completed 只表示调用返回；轮询取消也不总是取消执行。原生 manager 拥有进程树、输出、硬时限和 owner。新工具无 session API，每次 exec 是新 sh；shell 自建后台进程仍活在任务容器内，结束任务时整容器销毁。 |
| 工具超时与树清理 | `tools/shell_config.py::ExecToolConfig`、`tools/exec_session.py::ExecSessionManager`、`tools/shell.py::_kill_process_tree/_ProcessTreeOwner` | `test_hard_budget_counts_down_despite_output_and_repeated_waits`、`test_owner_close_stops_inline_tree_and_preserves_other_owner_work`；本轮 `timeout.json` | 原生 max_runtime 和 idle_action 各有语义，idle 默认 report 不是终止。Windows 原生 Job/Unix group 是进程生命周期控制，不等于文件/网络 sandbox。新工具默认最长 120 秒，超时销毁本 trial 整容器，保留后端失败而非宿主重试。 |
| Agent 总时限／取消 | `sdk/streaming.py::RunStream.aclose`、`agent/loop.py::aclose`；评测 `_run_nanobot_trial` finally、`real_bugs_eval.py::trial` 的 asyncio.timeout | 既有清理/预算修复证据；`test_agent_budget_timeout_is_not_reported_as_completed`；本轮 `cancel.json` 在中断前观察真实 child，中断后 No such container | SDK 关闭与 Agent 关闭负责协程及原生资源，新 adapter 追加容器关闭确认；仅取消 await 不证明 OS 子进程退出。本轮实际 timeout/cancel 回收验证针对 TaskEnvironment 的真实调用；总预算归因用既有可控测试，未做付费模型取消。准备阶段超时无主耗时，已开始 Agent 超时保留 budget_exceeded/valid fail；清理失败禁止评分。 |
| 工具失败反馈 | `tools/execution.py::_execute_tool_call`、`runner.py::_run_core` | `test_runner_returns_tool_exception_to_model_for_recovery`、`test_runner_preserves_tool_error_results_in_messages`；本轮 exit 1 返回 ToolResult.error，SDK 真实 pytest 成功输出进入 tool 消息 | 普通错误成为 tool 观察，CancelledError 向上传播；pytest 非零是探索反馈，不应自动当 provider 故障。新 backend 普通退出码保持可继续；backend 启动/通信故障记录 invalid；执行层已启动命令的自身时限在清理确认后直接判有效 fail（tests=not_run），不允许用 completed 掩盖终止原因；Agent 总预算超时保留原有效失败合同。 |
| 空回答／最终收尾 | `runner.py::_run_core/_request_finalization_retry/_try_finalize_after_max_iterations` | `test_runner_retries_empty_final_response_with_summary_prompt`、`test_runner_uses_specific_message_after_empty_finalization_retry`；旧五项 SSE/API 组合中两种空回答分别 valid fail/pass | 已有有界空回答恢复和预算后的无工具收尾；empty_final_response 仍是运行错误，业务分数由独立 grader 判断。无需在环境任务里再加恢复循环。旧组合确为 2 pass、2 valid fail、1 invalid，原“1 valid fail”摘要是笔误。 |
| 重复执行约束 | `tools/execution.py`、`utils/runtime.py::repeated_external_lookup_error/repeated_workspace_violation_error`、`filesystem.py` 的读取状态 | `test_runner_blocks_repeated_external_fetches`、`test_runner_throttles_repeated_workspace_bypass_attempts`、`test_repeat_requires_original_read_result_in_current_context` | 重复外查/越界有限制，原生读去重要求当前模型上下文保有完整原结果；不是任意命令幂等/恰好一次。容器 file worker 每次实际读取，不继承原生 read_file 去重；新工具集中没有 web fetch。 |
| checkpoint／持久化恢复 | `runner.py::_emit_checkpoint`、`loop.py::_checkpoint`、`session/recovery.py::restore_runtime_checkpoint`、`session/manager.py`、`webui/recovery.py::RecoveryCoordinator` | `test_completed_tools_wait_for_confirmation_after_restart`、`test_uncertain_tool_is_never_replayed`、`test_final_answer_is_restored_without_model_call` | awaiting_tools 的副作用结果未知；已完成结果可恢复消息，未知工具不能自动重放，完成答复可直接恢复。会话原子保存与 fsync 策略属于 SessionManager；后台进程、Docker 容器和外部副作用不在 transcript 内。本评测是临时单次任务，容器不恢复，未添加 checkpoint 重放。 |

源码路径以上均相对 `nanobot/`（测试相对仓库根）。不能从测试名称推断真实模型可靠性；本轮读过控制流与关键断言，复用已有运行证据，未为盘点逐机制重跑测试。

## 选择与责任边界

现有 Windows ExecTool 没有 bwrap/seatbelt 的文件与网络隔离。Docker Engine 29.9.2 与既有 `nanobot-real-bugs:20261023` 镜像实际可用；不假设 WSL 发行版、Linux 用户命名空间或 bwrap 可用。选择“宿主控制器 + 单任务容器工具”，无需系统安装或新镜像：现有镜像已有 Python 3.8.20、pytest 与旧项目依赖。把 SDK 整体搬进旧 Python 镜像既不兼容其 Python 3.13 环境，也会让模型凭据靠近不可信任务进程；新增通用 sandbox 后端只包 shell，无法同时解决文件树与生命周期，故不改生产后端。

薄适配复用 Nanobot 的 Tool/ToolRegistry、SDK 事件与既有 trial 记账，只在 `learning/task_environment.py` 管理 Docker、注册五个任务工具并提供容器系统提示。`learning/task_env_worker.py` 是容器内标准库入口，由控制侧固定 docker exec argv 传入，不 COPY 项目、不挂额外 helper、无新依赖。`TaskContext` 仅为本评测替换系统提示，避免宿主 Windows/Python/技能路径指示与 Linux 工具冲突。接缝使用 `bot._loop.tools/context`，属于内部接口，升级 Nanobot 时必须复核；没有为了环境重写推理循环。

[mini-SWE-agent 的 Environment 说明](https://mini-swe-agent.com/latest/advanced/environments/)将模型生成代码的执行交给独立 Environment；[DockerEnvironment 源码](https://github.com/SWE-agent/mini-swe-agent/blob/main/src/minisweagent/environments/docker.py)封装 docker exec 与运行目录。本实现只采用这种职责分离，不迁移其框架或权限配置。[SWE-bench evaluation](https://www.swebench.com/SWE-bench/guides/evaluation/)说明对补丁运行独立测试；此处沿用本题本 grader 和分母。

| 数据／进程 | 所在位置与能力 |
| --- | --- |
| SDK、Runner、provider、模型凭据 | Windows Python 3.13 控制进程；模型连接在控制侧。模型工具参数只能成为容器 worker 的 JSON 输入或容器 sh 文本，不能成为宿主 shell 文本。真实 key 本轮不读取；offline 配置只用 synthetic key。 |
| Agent 会话／临时配置／observations | 宿主控制侧；SDK ephemeral 会话不持久化，不将宿主会话/配置目录挂进任务。候选目录可能含 SDK 的 workspace-id，属于既有边界豁免；系统提示不加载候选记忆或宿主技能。 |
| 候选源码与公开测试 | 每 trial 新副本，唯一 bind 到任务 `/work`，可写；文件工具与命令都在容器操作同一树。公开测试属于候选树，改坏测试由独立 grader 的边界规则判 fail。 |
| 任务进程 | Linux 容器，65534:65534、只读根、可写 `/tmp` tmpfs 64 MiB、cap-drop ALL、no-new-privileges、2 CPU/512 MiB/128 PID、network none；不挂 Docker socket、主目录、整个 nanobot 或证据根。没有宿主 exec/exec_session/MCP/子 Agent 旁路。 |
| 隐藏测试、grader、参考态 | 宿主外部题库；Agent 容器完全不挂载。Agent stream、bot、任务容器清理后，原 `bugs.grade` 在另一只读挂载候选/外部 checks 的限时无网络容器验收同一产物。 |
| Langfuse | 原本机平台，SDK 与 OpenInference 从控制侧发送；任务网络隔离，无凭据环境转发。只由既有 platform._keys 内部获取授权服务凭据。 |

网络边界实际观察为容器仅 lo、到 1.1.1.1:443 的 connect_ex 返回 101；唯一 mount 是候选 /work，宿主 canary 与外部材料路径不可见。Docker `--network=none` 与无 socket 并不构成所有内核逃逸、Docker daemon 或镜像供应链风险的安全证明。资源配置依据 [Docker 资源约束说明](https://docs.docker.com/engine/containers/resource_constraints/)，本轮验证配置生效身份与执行/清理行为，没有压力测试 CPU/内存极限。

## 运行、测试与停止

从仓库根运行下列命令。无需新 build；不允许从整个项目目录构建任务镜像。现有 grader/依赖与镜像原样复用，未来重建测试镜像也只使用单独含 `real_bugs.Dockerfile` 的最小 context。

```powershell
$env:PYTHONUTF8='1'
$evalPython='D:/code/nanobot-runs/langfuse-native-20261023/.venv/Scripts/python.exe'
docker info --format '{{.ServerVersion}}'
docker image inspect nanobot-real-bugs:20261023 --format '{{.Id}}'
& $evalPython learning/real_bugs_eval.py offline --smoke --output-root D:/code/nanobot-runs/agent-execution-env-20261023
& $evalPython -m pytest -q learning/test_task_environment.py learning/test_real_bugs.py
```

`offline --smoke` 自动执行 copy → 配置 → `TaskEnvironment.start()` → SDK/read/edit/exec → stream.aclose → bot.aclose → TaskEnvironment.aclose → 独立 grader。启动和依赖准备在解题计时前，总预算绝对 deadline 不重置。`offline` 不加 smoke 时保留旧五场景入口，但工具/环境条件已是新版本；本轮只跑单题平台组合，没有重跑旧矩阵。`real` 入口仍接通同一环境，但本轮禁止运行，仍须用户另行明确次数和预算。

启动由固定 argv 生成：`docker run -d --pull=never --name <trial-container> --init --network=none --cpus=2 --memory=512m --pids-limit=128 --read-only --cap-drop=ALL --security-opt=no-new-privileges --user=65534:65534 --tmpfs /tmp:rw,nosuid,nodev,size=64m,mode=1777 --mount type=bind,source=<candidate>,target=/work -w /work nanobot-real-bugs:20261023 python -I -c "import time; time.sleep(86400)"`。没有 env/key 参数；shell 文本不拼入这个宿主命令。

公开测试在任务 exec 工具里直接运行 `python -m pytest -q -o addopts= -p no:cacheprovider <公开 targets>`。`working_dir` 为 /work 或其子目录；每次 sh 的 cwd/变量不持久化，后台命令仍受容器生命周期约束。文件工具支持 UTF-8 读（offset 从 1 开始、默认 200 行）、写、唯一精确替换、单目录列表；不暴露原生 apply_patch/grep/session，复杂操作可用同边界 exec。命令输出前 12000 字节回灌（目录列表也有界，低于 SDK 默认 16000 字符落盘阈值，避免返回容器不可读的宿主结果路径），其完整临时输出受 tmpfs 限制；命令自身时限默认 120 秒，由容器 worker 的 Popen 成功后 wait(timeout) 计时，达到时限后返回 command_time_limit/command_started/PID；控制侧随后删除整容器，确认清理后直接判有效失败（tests=not_run）。docker exec CLI 另留命令时限 +30 秒的控制等待上限，未收到执行层结果的等待超时仍为后端故障，不能凭 TimeoutError 类名当命令超时。

正常停止与异常清理由 `docker rm -f <trial-container>` 实现，随后 `docker ps -a --filter name=^/<trial-container>$ --format '{{.Names}}'` 必须为空。容器名在 trial 的 execution_environment 中；控制进程被硬杀而 finally 未执行时，操作者按该精确名称执行同一 rm 命令，不批量删除其他服务。daemon 不可达时清理不能确认，记录 invalid 并禁止 grader，不声称收尾已完成；不存在镜像使用 pull=never 直接失败，不回退宿主。

## 继承的正常路径证据与适用范围

仓库外 [REPORT](D:/code/nanobot-runs/agent-execution-env-20261023/REPORT.md) 记录命令、结果和边界。单题平台组合位于 `offline-20261023T151517943990Z`：1 attempt/1 valid/1 pass，3 个真实容器工具调用，公开目标 1 passed；Agent 资源回收后 grader 4 passed。4 个合成模型 span、3 个工具 span、1 个 pass score 的 API 读回与 SDK 对账通过；4.895 秒是该次 Agent/清理/grader 耗时，非真实模型性能。

边界、后台生命周期、超时、取消、启动失败用真实 Docker 验证；旧评测时钟、预算跳过、unknown 用量、空回答和 grader 合同复用原证据与本轮定向测试，不把环境变化算作能力提升。三题缺陷复现/参考验收仍沿用既有冻结验证；本轮仅 tqdm-1 完成新环境 SDK 端到端，没有宣称三题都在新环境被真实模型修复。后续对照基线须固定此环境版本、工具集合和系统提示，不能直接与旧宿主 shell 结果比较能力。
