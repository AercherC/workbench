# 三道真实开源 bug 的探索性测评准备

> 历史参考，非执行计划。Docker 路线已取消；本文的命令、旧授权、预算和当时状态只用于解释历史结果，不得据此启动服务、运行批次或安排验收。当前范围见 [learning/README](../../README.md#当前范围)。

归档说明（2026-10-25）：本材料已合并或降为参考，不再独立维护。当前设计、步骤与测试合同以 [主文档](../../README.md) 为准，已执行结果以 [基线页](../../BASELINE.md) 为准。

当前说明（2026-10-25）：以下保留三题准备与历史联调身份；三题真实批次及后续 20 题开发批次均已完成，见 [BASELINE.md](../../BASELINE.md)。本页“真实计数为 0”仅描述当时准备阶段。

日期：2026-10-23；Nanobot 源码基线 `130f4edefebdd6e0191fd9f97da930169912dce5`。题本仍为 `real-bugs-v2`，当前评测记录合同为 `real-bugs-outcome-time-v1`；本轮完成准备、确定性验收和本机模拟联调，没有调用真实模型。真实 `N_plan=N_attempt=N_valid=N_pass=N_invalid=0`，真实成功率、token 和费用均为 N/A。三题是探索性起点，不是排行榜或广泛能力结论。

2026-10-24 修订：task-docker-v2 修正命令时限归因：容器 worker 在 shell 启动后拥有命令 timeout；已确认 command_time_limit 且清理成功时直接记有效 fail（runtime_error、tests=not_run），写 repository_acceptance=fail，不伪造 pytest 输出。Docker 控制等待/启动/通信故障仍 invalid；清理失败优先 invalid；外层 Agent 预算/取消合同不变。单项 SDK + Langfuse/API 实测为 1 attempt/1 valid/0 pass/0 invalid、2 个合成模型 span、1 个 failed 工具 span；真实模型计数仍全 0，成功率/token/费用 N/A。新证据见 [命令时限修复报告](D:/code/nanobot-runs/agent-command-timeout-fix-20261023/REPORT.md)；v1 正常隔离/单题 pass 证据继续沿用，v1 将命令超时记 invalid 的结果不适用于新条件。

## 题本与实际验收

冻结题本为 [real_bugs.json](../../real_bugs.json)，当前评分修订 `real-bugs-v2`；完整初态、参考态、原始测试和 v1 历史证据位于 `D:/code/nanobot-runs/real-bugs-20261023`。v1 的原始 checks 与 `validation.json` 保持不变，v2 为 tqdm-1 单独建立 `checks-v2` 和 `validation-real-bugs-v2.json`。输入是完整上游提交树的源码导出，没有 `.git`、未来 refs 或参考补丁。公开提示是问题行为的人工摘要；Agent 不接收题本中的 fixed commit、参考目录或隐藏断言。原始许可随完整源码保留。

| 题目 | 真实来源与许可 | 缺陷 base → 修复 commit | 实际目标失败 / 参考验收 |
| --- | --- | --- | --- |
| tqdm 非零起始枚举 | [BugsInPy tqdm 1](https://github.com/soarsmu/BugsInPy/tree/master/projects/tqdm/bugs/1)；[上游修复](https://github.com/tqdm/tqdm/commit/c0dcf39b046d1b4ff6de14ac99ad9a1b10487512)；MPL-2.0 / MIT，具体文件见 LICENCE | `8cc777fe8401a05d07f2c97e65d15e4460feab88` → `c0dcf39b046d1b4ff6de14ac99ad9a1b10487512` | v2 缺陷态目标失败；参考实现、目标 + zip/map + 外部进度流检查：4 passed |
| tqdm 无长度迭代器布尔转换 | [BugsInPy tqdm 3](https://github.com/soarsmu/BugsInPy/tree/master/projects/tqdm/bugs/3)；[上游修复](https://github.com/tqdm/tqdm/commit/73962a47026dd980ac0758820efc9c41cbf938e0)；MPL-2.0 / MIT | `c2599e3cd6087429f48bae34347ec5d2473c8392` → `73962a47026dd980ac0758820efc9c41cbf938e0` | `test_bool` 对 generator 抛 TypeError；参考目标 + trange/nototal/disable：4 passed |
| PySnooper 单个 custom_repr 元组 | [上游 issue #144](https://github.com/cool-RR/PySnooper/issues/144)；[上游修复](https://github.com/cool-RR/PySnooper/commit/814abc34a098c1b98cb327105ac396f985d2413e)；MIT | `81868cd0ba676035172a2ad493253c8c6ac9b4d4` → `814abc34a098c1b98cb327105ac396f985d2413e` | `test_custom_repr_single` 不能解包 type；参考目标 + multiple-rule/string-IO/repr-exception：4 passed |

PySnooper 源自 BugsInPy PySnooper 2 的线索，但本题不是该条目原封不动的复跑：其原 buggy commit `e21a31162f4c54be693d8ca8260e42393b39abd3` 甚至没有 custom_repr 参数，修复范围会包含多个功能。最终采用修复提交的直接父提交，只保留 issue #144 的缺陷。原候选、原始 patch/元数据及尝试结果留在证据目录，不改写为最终题本成绩。

Git clone 首次因网络重置失败，随后从官方 codeload 导出源码。首次只移植测试单文件造成 PySnooper helper 缺失，参考态还缺 six；这次环境失败保存在 `validation-attempt1.json`。补齐参考提交的完整测试目录及必要依赖后，原 BugsInPy 初态也可复现，但因上述范围问题被替换；对应记录为 `validation-bugsinpy-original.json`。原 `validation.json` 保留 v1 三题结果；v2 的 `validation-real-bugs-v2.json` 只重验受评分变化影响的 tqdm-1，并从 v1 复用 tqdm-3 与 PySnooper 的 ready 结果。

## 执行与验收边界

当前入口采用 [task-docker-v2](CONTROL_AND_EXECUTION.md)：SDK/provider/模型凭据留在 Windows Python 3.13 控制侧，模型的 read_file/write_file/edit_file/list_dir/exec 全部在一个候选专属 Linux 容器 `/work` 操作；文件路径、系统提示、/bin/sh 与 Python 3.8.20 一致，原生宿主 shell/exec_session/MCP 不在工具集中。容器只挂候选，根只读、非 root、无网络、无 Docker socket；独立 grader 等待 stream、bot 和任务容器回收确认后运行。单题新环境 SDK + Langfuse、边界与 timeout/cancel 证据在 `D:/code/nanobot-runs/agent-execution-env-20261023`。题本/评分合同与冻结材料不变，以下旧组合记录标明历史条件。

[real_bugs.py](../../real_bugs.py) 提供 prepare/validate/grade。Python 3.8.20 的专用本机任务镜像 `nanobot-real-bugs:20261023` 使用 pytest 6.2.5、nose 1.3.7、python-toolbox 1.2.0、six 1.15.0；[Dockerfile](../../real_bugs.Dockerfile) 固定基础镜像 digest，并记录本次实际解析的依赖版本。tqdm 原条目要求 3.6.9，本次实测兼容 3.8.20；PySnooper 原条目为 3.8.1，本次实测 3.8.20。没有在宿主 Python 3.13 或 Conda base 安装旧依赖。

候选可修改各自包内多个 `.py` 实现文件，不能修改测试、配置、许可或包外材料，也不能提交符号链接。只忽略 Python/pytest 缓存及 SDK 自动生成的 `.nanobot/workspace-id`。外部 grader 先比较冻结初态与候选的实际文件边界，再执行原始上游行为测试；不比较 gold patch 的文字。SDK 文件/exec 工具在同一候选目录工作。参考提交的完整测试目录作为独立测试材料覆盖进容器临时副本；v2 的 tqdm 进度断言也位于独立只读检查目录，不进入 Agent 工作区。

测试容器只挂候选与测试目录，均只读，无网络、Docker socket、宿主用户目录、根 `.env`、参考实现或 grader 挂载；限制为 2 CPU、512 MiB、128 PID。grader 的单阶段时限为 60 秒，超时后强制移除该次容器。准备阶段已证明相同测试/环境/时限下参考通过，候选超时保留为有效失败。候选破坏测试/越界为有效 fail，测试 skipped；候选语法/导入错误可能使 pytest 以 2/4/5 退出，只有同环境参考控制通过才归为候选有效失败；参考控制、冻结材料、Docker 环境或 grader 本身故障归 invalid。

旧组合的 Agent 工具在 Windows 宿主执行，原生 workspace guard 仅为应用约束；该历史证据未验证任务进程隔离。当前 SDK 仍在宿主，但任务工具已进入专属容器，不能混淆两者。Langfuse 六容器仅用于观测，未承担 Agent sandbox；本轮没有重装或重启平台。

当前公开测试提示直接使用容器内 `python -m pytest -q -o addopts= -p no:cacheprovider <公开 targets>`，不再要求 PowerShell 的 docker run。新冒烟的 exec 真实执行 tqdm-1 公开目标为 1 passed，随后独立 grader 目标/回归/进度检查为 4 passed。旧 `public-test-entry.log` 的宿主 ExecTool/docker run 为 3 passed，仅作为旧入口证据保留；不在任务里嵌套 Docker。

## 只保留五组指标

| 组 | 冻结口径 |
| --- | --- |
| 任务验收 | `N_pass/N_valid`，并列 `N_plan/N_attempt/N_valid/N_invalid/N_pass`、未启动及未完成/未知数量。只认外部行为验收；超时有效失败保留分母，invalid 无 repository_acceptance 分数。逐题展示，不报 pass@k/显著性 |
| 工具调用 | 按 run + iteration + tool_call_id 去重。分母为已观察 `tool.started` 分派数；completed 为返回成功，failed（包括参数验证拒绝）为失败，缺终态单列 unknown 且留在分母。无调用 N/A；有 unknown 时成功/分派是下界。started 在参数验证前；completed 不表示 exec 后台进程已退出，也不表示任务修好；不声称覆盖全部模型工具提议或进程副作用 |
| 完成用时 | 候选工作区/依赖准备后开始，到 Agent 资源收尾及独立 grader 完成为止的端到端秒数，失败和 invalid 也保留。镜像下载/构建单列准备开销，不计解题速度；本轮准备耗时未精确计量，不用离线秒数填真实基线 |
| 模型逻辑请求 | RunResult.usage.request_count，含恢复和收尾；平台 GENERATION span 为独立核对来源，不相加，不等于物理 HTTP 重试次数 |
| token / 费用 | 输入、输出及 reported/estimated/mixed/unknown，保留 reported_tokens/estimated_tokens。RunResult 为总量、模型 span 为明细，分别核对。费用估算带模型价格来源/日期，不是账单；模拟 token 明标 synthetic，真实 token/费用仍 N/A |

不默认增加恢复率、重复调用识别、误宣告完成率、P99、综合分或 LLM judge。逐 trial JSON、patch、单份 REPORT 和 summary 足够，不新增生命周期 JSONL 或 dashboard。

## 入口与已做离线联调

在 `D:/code/nanobot` 运行，以下都是不付费入口；Python 3.13 的既有 SDK 评测 venv 复用原版本组合。第一次构建只在任务镜像不存在时做，本轮已构建，无需为复用旧证据再次构建。

```powershell
$py = 'D:/code/nanobot-runs/langfuse-native-20261023/.venv/Scripts/python.exe'
& $py learning/real_bugs.py prepare
Get-Content learning/real_bugs.Dockerfile -Raw | docker build -t nanobot-real-bugs:20261023 -
& $py learning/real_bugs.py validate --task tqdm-1
& $py learning/real_bugs_eval.py offline
& $py learning/real_bugs.py grade --task tqdm-1 --candidate '完整候选目录'
```

入口 [real_bugs_eval.py](../../real_bugs_eval.py) 复用原生 SDK、provider、工具注册/执行与事件、OpenInference 和 Langfuse 5.0.4；当前通过 task_environment 安装容器 file/exec 工具，旧组合使用宿主原生工具。官方 run_experiment(max_concurrency=1) 负责实验组织。offline 显式覆盖为合成环境变量/字面量凭据，所有模拟模型请求都指向随机 loopback SSE，不继承旧 v4 对真实 key 的依赖。只在本机 Langfuse 服务内部读取其既有 service/.env 项目凭据，不读取根 `.env`，没有 SaaS 上传。

最终组合实验为 `real-bugs-offline-20261023T103121591798Z`，[平台查看](http://127.0.0.1:3000/project/nanobot-eval/experiments/results?baseline=real-bugs-offline-20261023T103121591798Z)。`offline-20261023T103121591798Z/REPORT.md`、`summary.json` 和逐 trial JSON/patch 记录：预设脚本通过原生 read/edit/exec 修改 tqdm 后独立验收 pass；参数验证拒绝后清空测试为 valid fail；缺评分材料为 invalid。计数 3 plan/3 attempt/2 valid/1 pass/1 invalid，工具成功 5/6、失败 1、未知 0；三题模型逻辑请求 4/3/2，总计 9；端到端 4.097/0.923/0.894 秒。这些全部是 scripted 联调，不是真实模型任务成绩。

flush 后 Public API 有限读回核对全部 output、9 个模型 span、6 个工具 span，以及仅对应有效 trial 的 pass/fail 两项分数，invalid 无分数。RunResult 总用量与模型 span 总量分别一致。首次联调因 SDK 工作区身份文件误判边界、未显式设置 experiment_id 导致按错误 ID 查询失败，原结果/日志保留；只修正新入口，未重跑旧四/七项矩阵。后续一次最终组合使用修正后的题目提示、采集、评分和报告生成，验收通过。

定向检查命令 `& $py -m pytest -q learning/test_real_bugs.py` 最终为 3 passed（`focused-tests-passed.log`）；覆盖去重/unknown、多个实现模块修改、候选超时、候选语法收集失败和未获授权/预算时拒绝收费入口。既有外部 venv 未安装 pytest-asyncio，产生根配置 asyncio_mode 未识别警告；本组没有异步 pytest 测试，不影响其断言。语法收集用例首次暴露 pytest exit 4 被误记 invalid，补入参考控制后通过；失败日志保留。新分支的实际参考控制与候选失败已由定向检查覆盖；已通过组合中的正常 pass、边界 fail、缺材料 invalid 路径未改变，复用其结果，不再为无关改动重复模型联调。没有改运行时、依赖环境或共享生产调用方，因此不跑整个项目离线套件。

## 2026-10-23 复审修订：评分 v2 与单题对账

v2 在 `learning/real_bugs_checks/real-bugs-v2/tqdm_enumerate_progress.py` 增加外部行为检查：消费 `tenumerate(..., start=42, file=StringIO())` 后同时核对索引/值及指定流非空，不依赖耗时或进度文本。初始缺陷仍为有效 fail；只移除进度显示的候选在新断言失败；参考控制从缺陷树复制后仅叠加上游允许的 tqdm 实现文件，保留冻结测试，4 项通过。复审报告指出上游 reference 本身也改了 `tests_contrib.py`，直接将整棵 reference 当候选会触发边界拒绝；控制候选因此只使用允许的实现文件，测试仍来自冻结初态与 v2 外部检查。旧 checks 与 v1 验证没有覆盖或改写。

评测回调现在在预算允许后、工作区准备前登记 attempt；工作区、Agent、grader 或产物保存异常转为含 `trial_id`、阶段和异常类型的 harness-invalid 记录，并保留已经得到的 RunResult 用量。预算只由单题回调累计一次，未知用量仍为 `null`/N/A 并停止后续试次。未启动项单独记录实际预算停止原因；计划 ID、本地 started/skip 记录和官方 `experiment.item_results` 对账，未解释缺项会使批次计数条件失败。pytest/Docker 启动失败且没有 pytest 输出也按 grader invalid 处理，不当作候选失败。

实际安装的 Langfuse 5.0.4、`tracing_enabled=False`、零模型调用的合成异常路径记录：1 项已启动 OSError 为 invalid，未知 token/费用为 N/A，后续 1 项以 `usage_unknown_after_trial` 跳过；SDK 过滤的第 3 项未进入 `item_results`，对账判失败。证据在 `sdk-exception-accounting.json` 与 `sdk_exception_accounting.py`。

历史 v2 scripted + Langfuse 联调为 3 plan / 3 attempt / 2 valid / 1 pass / 1 invalid，0 未启动、0 未对账；API 读回 9 个合成模型 span、6 个工具 span和两项有效 repository_acceptance。该证据按当时记录合同解释：普通空回答被记 invalid，计时起点含工作区准备；它不是当前分母与计时口径的证据。摘要位于 `D:/code/nanobot-runs/real-bugs-fixes-20261023/REPORT.md`，Experiment 为 `offline-20261023T131817503704Z`；原 v1/v2 证据均保留。

## 2026-10-23：空回答归因与计时边界

题本保持 `real-bugs-v2`，仅将评测记录合同升为 `real-bugs-outcome-time-v1`。`run_outcome` 现在按 SDK 结构化 stop reason 记录：正常 `completed`、空最终回答/provider 错误/迭代耗尽的 `runtime_error`、绝对预算超时的 `budget_exceeded`；provider/stream 异常与未知停止原因仍为 invalid。仅当原生 stop reason 明确为 `empty_final_response` 且清理成功时继续对已保存候选独立评分，评分器/材料/清理故障仍 invalid，正常候选超时仍是有效 fail；SDK 原始 stop reason、error、异常类型和阶段保留在 trial 记录中。

attempt 仍在预算通过后、准备工作区前登记；执行计时从工作区和必要 Nanobot 配置准备完成后开始，到 Agent 流与资源清理、独立 grader 完成后结束。准备失败仍有已启动 invalid 记录，`duration_seconds=null` 且报告显示 N/A；主计时不重置批次 `budget.deadline`。预算用量仍只由单题回调累计一次，未知用量、预算 skip、item_results 对账和 artifact 保存合同继续适用。

官方方法只借用测量责任和计时边界：[Inspect Scoring Policy](https://inspect.aisi.org.uk/scoring-policy.html) 区分模型答案失败与运行/测量故障；[Inspect error handling](https://inspect.aisi.org.uk/handling-errors.html) 的 `score_on_error` 展示错误记录与基于已保留状态评分可以并存，我们只采用该责任分离，不采用其重试策略。[SWE-bench get_eval_report](https://github.com/SWE-bench/SWE-bench/blob/main/swebench/harness/grading.py#L298) 以独立测试决定 resolved 并保留 `infra_failure`；[evaluation guide](https://www.swebench.com/SWE-bench/guides/evaluation/#understanding-evaluation-results) 区分已评分失败与未评分/基础设施错误，我们不套用其总分分母或空补丁规则。[Inspect run.py](https://github.com/UKGovernmentBEIS/inspect_ai/blob/main/src/inspect_ai/_eval/task/run.py#L2557-L2578) 在 sandbox 环境初始化后记录单调时钟；本入口只采用准备与执行分开计时，仍计 Agent、清理和 grader 的端到端墙钟，不扣等待时间。

定向检查 `& $py -m pytest -q learning/test_real_bugs.py` 为 11 passed（外部 venv 对 `asyncio_mode` 有一条既有未知选项警告），覆盖准备计时/准备失败 N/A、Agent 时间预算、provider 错误、grader invalid 阶段、空回答和既有边界合同。一次本机 scripted SSE + Langfuse 联调为 5 plan / 5 attempt / 4 valid / 2 pass / 2 valid fail / 1 invalid，0 skip、0 unaccounted；空回答均命中 `empty_final_response`，每个消耗 3 次请求/10 条预置空响应，未耗尽脚本。未修候选为 valid/fail，已修候选为 valid/pass，缺评分材料 invalid 且无分数；Public API 读回通过，共 15 个合成模型 span、6 个工具 span、4 项有效 repository_acceptance。报告与逐题材料位于 `D:/code/nanobot-runs/real-bugs-outcome-time-fixes-20261023/offline-20261023T143502232957Z/`；没有重跑未受影响题目/旧矩阵或全项目测试。旧 `real-bugs-fixes-20261023` 结果继续保留为历史记录合同证据。

## 当时的 WebUI 准备记录

2026-10-23 当时检查未发现 WebUI bundle 或 node_modules，仅解析了仓库外专用配置，没有启动实例或进行浏览器操作。该配置使用不可用的模型占位，不是可运行聊天验收。旧启动命令已移除；后续安装包和 Gateway HTTP 检查见 [2026-11-02 记录](../../BASELINE.md#审查修正与安装包验收2026-11-02)，真实浏览器操作仍未验收。
