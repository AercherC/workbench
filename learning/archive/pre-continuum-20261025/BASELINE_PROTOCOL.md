# 首轮真实基线协议

> 历史参考，非执行计划。Docker 路线已取消；本文的命令、旧授权、预算和当时状态只用于解释历史结果，不得据此启动服务、运行批次或安排验收。当前范围见 [learning/README](../../README.md#当前范围)。

实际批次状态（2026-10-24，Asia/Shanghai）：唯一授权的 deepseek-flash 批次已完成，tqdm-1、tqdm-3、pysnooper-144 各运行一次；N_plan=3、N_attempt=3、N_valid=3、N_invalid=0、N_pass=3、未启动=0。总用量为 98,236 个 reported tokens（输入 95,273、输出 2,963），峰值单价估算费用 0.0321375 USD；三题准备后 Agent、清理与 grader 耗时合计 45.896 秒。入口本地结果、patch 和 Public API 读回位于 [真实运行报告](D:/code/nanobot-runs/real-baseline-20261024/real-20261023T172251504494Z/REPORT.md)；根目录旧 [前置报告](D:/code/nanobot-runs/real-baseline-20261024/REPORT.md) 与 preflight.json 保留为首次缺少进程凭据时的历史记录，不代表本次成绩。本轮之前单独授权的连通性检查 reported 10 tokens、1.411 秒，独立于这三次 trial 计数与用量，证据见 [连通性记录](D:/code/nanobot-runs/model-connectivity-20261024/result-20261023T171415707478Z.json)。

## 授权及固定条件

仅 deepseek-flash，按 tqdm-1、tqdm-3、pysnooper-144 顺序各一次，共三个计划 trial，串行、新候选及 ephemeral 会话；总 token 停止阈值 600000，费用估算停止阈值 1 USD，Agent 批次绝对时限 1800 秒。token/费用在 trial 间核算，在途 trial 可超阈值；清理与评分仍完成。不追加付费 smoke、重采失败题、扩题或重置预算。

上游 HEAD 130f4edefebdd6e0191fd9f97da930169912dce5；题本 real-bugs-v2、记录合同 real-bugs-outcome-time-v1、执行环境 task-docker-v2。使用既有冻结初态/参考态/外部 checks、五个候选容器工具、TaskContext 系统提示与 task_prompt。宿主 SDK Python 3.13、容器 Python 3.8.20；网络 none，命令默认/最大 120 秒，控制等待余量 30 秒，独立 grader 60 秒。沿用当前 provider 标准内部重试，不做 trial 级重试。

原 _RealBudget 纯计算已确认 planned=3、real 主循环 40、effective_tokens_limit=600000、每请求输出 cap=4096；temperature=0、reasoning_effort=none、原生 streaming Chat Completions。每请求 cap 由批次预算及计划次数计算，后续不能只固定名义预算。

2026-10-24 再次只读核对 [DeepSeek 官方价格页](https://api-docs.deepseek.com/quick_start/pricing/)：deepseek-flash 当前对应 DeepSeek-V4.1-Flash-1017；保守估价使用峰值 cache-miss 输入 0.30 USD/1M、输出 1.20 USD/1M。此为估算而非账单，模型别名不锁定权重；本次运行证据仅记录 `deepseek-flash` 别名，没有解析后的固定权重版本字段。

## 唯一批次命令

实际执行时由仓库外无密钥启动脚本在控制侧 Python 进程中用 `dotenv_values(D:/code/nanobot/.env, interpolate=False).get("DEEPSEEK_API_KEY")` 读取唯一获准变量并设置同进程环境，再把原入口的下列参数交给评测 CLI；不加载其他环境变量、不显示或复制密钥、不把它传入任务容器。本机 Langfuse 项目凭据由既有 `platform._keys()` 从已授权的 `D:/code/nanobot-runs/langfuse-native-20261023/service/.env` 内部加载。

```powershell
& 'D:/code/nanobot-runs/langfuse-native-20261023/.venv/Scripts/python.exe' 'D:/code/nanobot-runs/real-baseline-20261024/run_authorized_batch.py'
```

启动脚本在进程内设置 `sys.argv` 为 `learning/real_bugs_eval.py real --authorize-real --n-per-task 1 --max-total-tokens 600000 --max-total-cost-usd 1 --max-total-seconds 1800 --output-root D:/code/nanobot-runs/real-baseline-20261024` 后调用原入口。模型请求已按该授权实际发生；不重置预算、不增加 trial，也不以本次连通性检查替代任何题目。

## 首次真实批次结果

实际配置为上游 HEAD `130f4edefebdd6e0191fd9f97da930169912dce5`、题本 `real-bugs-v2`、记录合同 `real-bugs-outcome-time-v1`、执行环境 `task-docker-v2`、镜像 `nanobot-real-bugs:20261023`（image ID `sha256:e6cb789b0f857b95b84462244ec4f71a424eb21ab420cd3030e5f1173716bb4d`）、deepseek-flash、temperature=0、reasoning_effort=none、40 轮、每请求输出 cap=4096；Docker 任务侧 Python 3.8.20、network=none，五工具为 read_file、write_file、edit_file、list_dir、exec。

| Trial / 题目 | 验收 | 逻辑请求 | 工具成功/分派（失败/未知） | 准备后耗时（秒） | 输入/输出 tokens（来源） | 费用估算 USD |
| --- | --- | --- | --- | --- | --- | --- |
| 01-real / tqdm-1 | pass | 10 | 9/9（0/0） | 14.995 | 34,770/959（reported） | 0.0115818 |
| 02-real / tqdm-3 | pass | 11 | 10/10（0/0） | 18.794 | 40,169/1,232（reported） | 0.0135291 |
| 03-real / pysnooper-144 | pass | 7 | 7/7（0/0） | 12.107 | 20,334/772（reported） | 0.0070266 |

三题 SDK 均以 `completed` 结束，独立 grader 均为 valid pass，资源清理均确认成功；26/26 个工具调用成功返回。计划、本地 trial 与 SDK item_results 的 trial ID 对账通过；Langfuse Public API 逐题读回输出、pass 分数、模型 span 数、工具 span 数和 reported 用量均通过。SDK RunResult 是总用量口径，平台模型 span 是逐请求明细，不相加。

逐题 Agent 补丁与测试反馈见运行报告。所有题目均通过，因此没有实际失败可分析，也没有证据支持额外机制候选；本结果只描述已用于 harness 开发的三题单次探索性批次，不代表盲测、pass@k、统计显著性或广泛能力。

## 结果及后续比较

沿用入口 summary.json、逐题 JSON/patch、REPORT.md 和 Public API 读回。五组指标为：任务验收与 N_plan/N_attempt/N_valid/N_invalid/N_pass/未启动；工具成功/分派及失败/未知；准备完成后的 Agent+清理+grader 耗时；逻辑模型请求数；输入/输出 token、reported/estimated/mixed/unknown 来源及费用估算。失败和 invalid 的实际开销均保留，unknown 为 N/A；SDK 汇总与模型 span 明细分别对账，不能相加。平台读回只查询本批次，不再写入或重复运行 Agent。

SDK completed 与工具成功均不能替代独立验收。确认命令时限且清理成功依现合同计 valid fail/runtime_error/tests=not_run；控制后端故障或清理失败仍 invalid。逐题分析实际工具参数/返回、公开测试、patch 与停止原因。没有真实失败轨迹前，不提出或实施恢复机制。

三题已用于 harness 开发，本批为探索/开发集，单次结果不称盲测、pass@k、统计显著或广泛能力证明。后续最多选择一个由实际失败支持的机制及责任模块；本轮不实施核心改进或 B 组。A/B 必须固定题目、实际输出 cap=4096、模型及可得版本信息、生成参数、提示、工具、环境和资源条件；若改变次数或总预算，先确认 cap 是否改变。对照逐题保留 fail→pass、pass→fail 与成本差异，不挑最好一次；重复次数、顺序及总预算需事先另行授权。

新增20开发/50保留题本的冻结、环境、预览与未来统计约定集中见 [扩展评测协议](EXPANDED_BASELINE_PROTOCOL.md)；其确定性准备和本机 scripted 接缝不改变上述三题历史成绩，新增真实批次尚未授权。
