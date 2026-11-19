# Nanobot 原生 Langfuse 评测基线

> 历史参考，非执行计划。Docker 路线已取消；本文的命令、旧授权、预算和当时状态只用于解释历史结果，不得据此启动服务、运行批次或安排验收。当前范围见 [learning/README](../../README.md#当前范围)。

本次真实批次的授权、实际状态与结果入口见 [首轮真实基线协议](BASELINE_PROTOCOL.md)；更早的离线与前置记录保留其历史证据身份。

记录日期：2026-10-23。源码基线为 `130f4edefebdd6e0191fd9f97da930169912dce5`，仓库内本轮改动仅在未跟踪的 `learning/`；未修改 `nanobot/`、`tests/`、`pyproject.toml`。

2026-10-24 执行前修订：task-docker-v2 修正命令时限归因：容器 worker 在 shell 启动后拥有命令 timeout；已确认 command_time_limit 且清理成功时直接记有效 fail（runtime_error、tests=not_run），写 repository_acceptance=fail，不伪造 pytest 输出。Docker 控制等待/启动/通信故障仍 invalid；清理失败优先 invalid；外层 Agent 预算/取消合同不变。单项 SDK + Langfuse/API 合成实测为 1 attempt/1 valid/0 pass/0 invalid、2 个合成模型 span、1 个 failed 工具 span；当时真实模型计数为 0。新证据见 [命令时限修复报告](D:/code/nanobot-runs/agent-command-timeout-fix-20261023/REPORT.md)；v1 正常隔离/单题 pass 证据继续沿用，v1 将命令超时记 invalid 的结果不适用于新条件。该执行前状态已由本页所链真实批次报告更新。

## 当前状态

2026-10-24 新增开发集真实批次已完成：real-bugs-expanded-v1的20个dev各1次，18 pass、2 valid fail、0 invalid、0未启动/漏项；2,563,462 reported tokens、峰值单价估算0.8081805 USD。SDK与平台对账通过，holdout未运行，无重采或B组。授权/实际条件、逐题失败分析与尚未实施的唯一机制候选集中见 [扩展协议](EXPANDED_BASELINE_PROTOCOL.md) 和 [真实开发批次报告](D:/code/nanobot-runs/expanded-dev-baseline-20261024/real-20261024T023833519258Z/REPORT.md)。下文原三题3/3及历史准备记录保留各自身份，不合并成绩。

首轮真实基线于 2026-10-24 在该 [task-docker-v2](CONTROL_AND_EXECUTION.md) 环境完成：deepseek-flash 三题各一次，`N_plan=3,N_attempt=3,N_valid=3,N_invalid=0,N_pass=3`；独立 grader、容器清理、计划/SDK 对账及 Langfuse Public API 读回均通过。总 reported usage 为 98,236 tokens，峰值单价估算费用 0.0321375 USD；详细逐题数据见 [首轮真实基线协议](BASELINE_PROTOCOL.md) 和其链接的 [运行报告](D:/code/nanobot-runs/real-baseline-20261024/real-20261023T172251504494Z/REPORT.md)。SDK/provider/观测位于宿主 Windows/Python 3.13，候选文件与命令工具在 Linux/Python 3.8.20 的单任务容器 `/work`；仅五个候选工具开放，network=none，资源收尾后独立 grader 验收。此前 v1 scripted 平台组合仍用于验证执行环境，不能与这次真实模型成绩合并；下面的旧组合和原生宿主工具记录按历史范围保留。

真实开源题本为 `real-bugs-v2`，评测记录合同为 `real-bugs-outcome-time-v1`，入口为 [real_bugs_eval.py](../../real_bugs_eval.py)，题目来源与准备证据见 [真实任务准备](REAL_TASKS.md)。tqdm-1 的参考控制包含外部进度行为断言并为 4 passed；其他两题的 v1 ready 结果按题本协议复用。此前五场景记录合同证据位于 `D:/code/nanobot-runs/real-bugs-outcome-time-fixes-20261023/offline-20261023T143502232957Z`：5/5 attempt，对账和 Langfuse API 读回通过，4 valid / 2 pass / 2 valid fail / 1 invalid；旧 `real-bugs-fixes-20261023` 结果保留为先前记录合同的历史证据。真实三题结果见上方报告；旧组合的 Windows Agent 未做进程 sandbox，当前 task-docker-v2 已将任务工具迁入专属容器，详见上节。WebUI 缺 bundle/依赖，未运行。

`real_bugs_eval.py` 在预算通过后立即登记 attempt，异常记录保留阶段、类型及已取得用量；unknown 用量保持 N/A 并停止后续 trial，budget skip 单列原因。仅在 SDK 明确 `empty_final_response` 且资源清理成功时对同一候选调用独立 grader，run error 与 grader 结果分别记录；provider/stream 异常、未知 stop reason、准备/清理/评分故障仍为 invalid。主 duration 从工作区与配置准备后计至 Agent 清理和 grader 完成，准备失败为 N/A，绝对批次 deadline 不重置。每批按计划 ID 核对本地 attempt、显式 skip 和官方 SDK `item_results`，未解释缺项不能通过。

合成机制入口是 [langfuse_eval.py](../../langfuse_eval.py)，使用 Nanobot `run_streamed()`、公开 run/tool events、Langfuse 原生 agent/tool observations、OpenInference OpenAI 插桩和 Python SDK v5 OTLP exporter。模型 span 的输入与输出正文隐藏；工具 observation 保留调用参数和结果，因此真实评测应只连专用的本地 Langfuse 项目，不把代码轨迹发往未核准的外部服务。

仅开放 Nanobot 原生 `file` 与 `exec` 工具组，工作区路径限制不构成进程级 sandbox。入口不改 Runner、provider 或工具执行策略；请求由原生 SDK 和配置的 DeepSeek-compatible endpoint 执行。

隔离环境位于仓库外 `D:\code\nanobot-runs\langfuse-native-20261023\.venv`：Python `3.13.2`、Langfuse `5.0.4`、OpenAI `3.36.0`、OpenInference `0.1.65`、OpenTelemetry SDK `1.45.1`；`pip check` 通过。环境清单与完整锁定依赖见该目录下 `environment.json` 和 `requirements.lock.txt`。Langfuse 官方文档支持 Python SDK 与当前 self-hosted 部署组合（[版本兼容说明](https://langfuse.com/docs/compatibility)）。

此前专用平台验收：Docker Desktop 更新至 4.96.3 / Engine 29.9.2 后，启动及一次正常重启均通过。通过 [薄平台入口](../../langfuse_platform.py) 对专用 Langfuse 4.67.0 执行四项本机 SSE trial，实际项目为 `nanobot-eval`，Experiment 为 `platform-20261023T090851012361Z`。真实 ingest/readback 通过：四项分类为 pass/fail/fail/invalid；三项 categorical score 精确绑定对应 task observation/trace，invalid 无分数；8 个模型 span、4 个工具 span 的父子关系和闭合时间符合预期。独立读回进程及最后的新 API 客户端均查询实际平台。证据为 `D:/code/nanobot-runs/langfuse-platform-20261023-integrated/summary.json`，详细界限和历史失败记录见 [平台验收](LANGFUSE_PLATFORM.md)。UI 未检查；四项都是合成验收，真实模型调用仍为 0。

## 一次 trial 的执行链路

`_real()` 先验证显式预算与本机 Langfuse 端口，再加载服务凭据并建立串行的 `Langfuse.run_experiment()`；它不决定 Agent 何时调用工具。`_real_task_runner()` 在预算允许时为 trial 复制初态工作区、写出 Nanobot 配置，再进入 SDK 运行函数。

`_run_nanobot_trial()` 用 `Nanobot.from_config()` 和 `run_streamed()` 启动原生 Agent，立即消费公开 run/tool 生命周期事件，并把工具终态与 `tool_call_id` 对齐；reasoning 和文本增量不会保存。工具 observation 在 SDK `tool.started` 到同一调用 `tool.completed`／`tool.failed` 之间创建和结束，记录的是 SDK 分派到 after_iteration 终态的区间；`tool.completed` 只表示工具调用返回，不表示后台子进程结束。流和 Agent 在任何返回或取消前关闭，随后才允许 grader 检查产物。Nanobot Runner 仍负责模型请求、工具循环、结果回灌及 stop reason。Langfuse 只承载 agent/tool observations；OpenInference 将 OpenAI ChatCompletion 记录为模型 span，并隐藏模型输入／输出正文。

trial 完成后，`_real_task_runner()` 调用外部 `grade_v4.py`。参考实现的公开测试与隐藏检查在相同限时下先通过后，候选代码的阶段超时会保留为有效业务 `fail`；参考控制、worker 协议、grader 进程或环境故障无法判定时记为 `harness_invalid`。在运行候选 pytest 或隐藏动态导入之前，v4 先将候选文件与冻结初态比较；候选改坏、清空或删除公开测试等越界产物是有效 `fail`，并把未运行的阶段标为 `skipped`。初态或参考态测试缺失仍属 grader 无效。默认 public pytest 上限为 120 秒，隐藏检查为 10 秒；外层 grader 总超时仍属归因未明。预算耗尽且清理成功时记录为有效的 `budget_exceeded`／`not_run`，不生成分类分数；清理失败时不调用 grader。Langfuse evaluator 只为有效且已验收的 `pass`／`fail` 返回 categorical score。工具参数与返回结果会进入 trial observation。工具筛选目前经 `bot._loop.tools` 访问 Nanobot 内部 registry，因此 Nanobot 升级后需复核该接缝；工作区路径约束仍不是进程隔离。

## 离线证据

执行命令为 `& D:\code\nanobot-runs\langfuse-native-20261023\.venv\Scripts\python.exe learning\langfuse_eval.py offline`。最终摘要、各场景结果和日志位于 `D:\code\nanobot-runs\langfuse-native-20261023\evidence\offline-20261023T041551414354Z`。

离线场景覆盖真实 `read_file` 回灌、参数校验失败后调用 `write_file` 修复、OpenAI SDK HTTP 400/`BadRequestError` 和 `ExecTool` 中的解释器／pytest 路径探针。OpenInference 开启与关闭时，Agent 结果及结构化请求投影相同；官方 OTLP exporter 的 protobuf 请求由临时本机 sink 接收，插桩组有 8 个模型 span、未插桩组为 0；注入 HTTP 503 后 Agent 结果保持一致。官方 `Langfuse.run_experiment()` 在无后端模式完成 `pass` 与 `fail` 两个本地 categorical 评分，`experiment_url=null`，没有平台 trace。

这些是 scripted 机制验证，不是真实模型 trial：`N_plan=N_attempt=N_valid=N_pass=0`。没有读取仓库根 `.env`，没有发出 DeepSeek 请求，也没有启动 Docker 容器或连接 Langfuse UI。

## 题本与 grader

三道合成修复题、原外部 v2 grader 和参考修复位于 `D:\code\nanobot-runs\langfuse-native-20261023`。原 `grade_v2.py` 和评分材料保持不变；v3 保留限时和参考控制逻辑，当前适配器使用新增的 `grade_v4.py`，在候选代码执行前复用文件快照规则审计边界。三份初态仍判失败，三份参考修复均通过，且旧 clamp 错误补丁仍被拒绝；v3 与 v4 均保留以供版本比较。v3 的新鲜日志见 `D:\code\nanobot-runs\langfuse-followup-fix-20261023\grader-v3`，v4 边界分类证据见 `D:\code\nanobot-runs\langfuse-boundary-fix-20261023\official-experiment-v4\experiment-result.json`。参考修复来源与 v2 fixture 元数据为 `fixtures-v2\20261023T040106479866Z\metadata.json`。

## Langfuse Compose

官方 [v4.67.0 Compose 源文件](https://github.com/langfuse/langfuse/blob/v4.67.0/docker-compose.yml)、生成的 Compose、loopback-only 端口配置和服务密钥文件都在仓库外 `D:\code\nanobot-runs\langfuse-native-20261023\service`。server/worker 镜像固定为 `4.67.0`；Compose YAML SHA-256 为 `B89ED17DB9F4C2C67A1CB2698E7B02D4BAD337B039968FDC2FFEACBDC9777682`。

首次准备时，`docker compose --file ... --env-file ... config --quiet` 成功解析配置，`docker info` 因 Docker Linux Engine named pipe 不存在而失败；当时 Compose、UI 和平台端 trace 均未运行。之后的恢复与平台结果见本文件“当前状态”。密钥只存在于仓库外受限 ACL 的 service `.env`；平台薄入口仅在 Python 内按授权路径加载，不复制到源码或证据。

2026-10-23 初次平台集成轮新增 [langfuse_platform.py](../../langfuse_platform.py)，模型使用显式合成 key 与 loopback SSE，复用正式 trial runner/grader。该次 daemon 前置检查为 blocked，原摘要 `D:/code/nanobot-runs/langfuse-platform-20261023/summary.json` 保留当次未运行平台的事实，不代表后续恢复后的当前状态。既有 v4 独立复审证据保留原身份；本次仅新增/修复薄启动器和真实查询边界，上游运行时、原适配器、grader 和 Python 依赖未改。

## 真实批次边界

真实批次入口要求显式传入 `--n-per-task`、`--max-total-cost-usd`、`--max-total-tokens` 和 `--max-total-seconds`，并先确认本机 Langfuse 可连接，之后才读取必要凭据。费用按 DeepSeek 官方页面在 2026-10-23 记录的峰值 cache-miss 价格估算：输入 `$0.30/1M`、输出 `$1.20/1M`（[DeepSeek pricing](https://api-docs.deepseek.com/quick_start/pricing/)）。预算在 trial 间核算；单个在途 trial 的实际账单可能超过剩余估算预算，故该估算不是 provider 侧强制限额。本轮没有运行该模式。

## 历史 Inspect 记录

Inspect bridge 现已退役。旧脚本、旧 baseline、grader、题本、参考答案和 `.eval` 文件保留在 `D:\code\nanobot-runs\inspect-baseline-20261022\archive` 与原始 Inspect run 目录；旧基线正文副本是 `archive\BASELINE.md.inspect-history.md`。历史 JSONL trace 设计见 [TRACE_IMPLEMENTATION.md](TRACE_IMPLEMENTATION.md)，不能将其中历史记录器描述为当前实现。

## 2026-10-23：Langfuse 评测缺陷复核修复

针对 trial 清理、tool span 时序和 grader 有效性三项复现更新了 [Langfuse 评测入口](../../langfuse_eval.py)。`RunStream.aclose()` 与 `Nanobot.aclose()` 在正常结束、流异常、取消和总时长超时后执行；grader 只在清理成功后运行。工具 span 以真实 SDK dispatch/terminal 事件对齐，缺失终态保留为 unknown。有效业务失败与 harness 无效分开统计，invalid／not_run 不生成 Langfuse categorical score。

固定 HEAD 和外部 v2 grader 未改变；新增 v3 grader 后，原始 12 项离线断言再次全部通过。随后 v4 修复了候选删除或清空公开测试会被误判为 grader 无效的问题；其定向结果和官方 SDK `run_experiment()` 本机 SSE 证据见 [缺陷修复与证据记录](LANGFUSE_REVIEW_FIXES.md)。真实 DeepSeek trial 数仍为 0，Docker daemon 和 Langfuse UI 尚不可用；本机 SDK 结果不代表平台端存储或 UI 集成成功。

## 2026-10-23：候选测试文件边界归因修复

复核发现，候选测试文件在 Agent 工作区中被清空时，pytest 的“未收集测试”结果会让 v3 将整个 trial 记为 `harness_invalid`；测试文件被删除时更早在预检返回 invalid，二者都绕过文件范围检查。v4 在候选 pytest 和隐藏动态导入前比较冻结初态与候选文件快照，复用已有边界规则：候选测试文件改动、删除和非目标文件新增均为有效边界失败，相关代码执行阶段标记 `skipped`；冻结初态或参考态的可信测试缺失仍属 invalid。pytest 官方将退出码 5 定义为“未收集到测试”，该状态本身不区分候选越界和测试环境故障，因此由本题边界策略归因；Inspect Evals 对 grader／sandbox／依赖失败政策的 issue #2599 在本次核查时仍为 open，并非已定稿的通用标准。

`grade_v4.py` SHA-256 为 `d61a8385c2417d5361e5112c850a28217c083f4b60a23039d88369b9b6c52fed`；v2 和 v3 文件原样保留，哈希分别为 `f12dc0140a018c8552e91559a2733ef7c7871ec2a521e9de5c7d5c398efe11c2` 和 `5eabe4397e4df2b5d80ac4b1f70e28da607edc06d08aa5ddfc7825a4fb4e64db`。官方 `Langfuse.run_experiment(max_concurrency=1)` 七项本地场景均符合预期：参考修复 pass、普通错误实现 valid fail、清空／删除测试及新增非目标文件均为带 `fail` 分数的有效失败；缺少冻结初态或参考测试为 invalid 且无分数。四个真实 Nanobot Agent 本机 SSE 场景计数 `N_plan=4,N_attempt=4,N_valid=4,N_pass=1,N_invalid=0`。证据在 `D:\code\nanobot-runs\langfuse-boundary-fix-20261023`；本地 OTLP sink 只验证 SDK span 导出，未验证 Langfuse 控制面、分数存储或 UI。原 v3 的 usage、timeout 与 12 项 offline 结果保留为 v3 证据，未声称由 v4 重跑。
