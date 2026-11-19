# 历史结果与证据基线

更新日期：2026-11-02。固定源码：`130f4edefebdd6e0191fd9f97da930169912dce5`。本页只记录各日期实际发生的结果及其适用边界，不是执行计划。当前范围以 [README](README.md#当前范围) 为准：Docker 开发、排障和真实容器验收已取消，历史缺测不再生成对应待办；旧模型预算和命令不构成新授权。历史修复基线、N1/N2 开发观察和 Dream 单作业证据保持原身份，没有新模型评分或用量。历史准备材料见 [整理前基线](archive/pre-continuum-20261025/BASELINE_BEFORE_CONTINUUM.md)。

## M1 跨代同步恢复：2026-11-12

修复前，永久截断的活进程与持有连接错误排期的重启路径各有一条回归在 `/new` 后等待同步超时。修复后离线定向组合 96 passed，覆盖这两条路径和旧抽取仍在途时新代保存，验证新证据自动抽取并只提交一次，旧批准仍可检索。同代暂停、暂时故障退避与耗尽、显式同步、旧库前缀和来源身份沿用已有覆盖。

离线复核命令：`.venv/Scripts/python.exe -m pytest -q learning/test_memory_extraction.py learning/test_project_memory.py learning/test_host_sync.py learning/test_public_eval.py learning/test_public_compare.py learning/test_fact_contract.py`。

仓库外证据 `D:/code/nanobot-runs/m1-generation-20261112/smoke.json`。使用现有 deepseek-flash/public-small，单次请求固定走同一 Provider 支持的 Chat Completions，关闭 thinking，max_tokens=1500、temperature=0，避免 Responses 降级重发。两次均为 stop，账本分别记录 1134 和 576 reported tokens，共 1710，实际金额未知。ba358f49 的 5 条候选均可逐字回指原文，保留周末和工作日的学习时间及 Coursera 专项计划，其中一条代词摘录需要原句上下文。a2f3aa27 的 2 条候选均可逐字回指原文，保留较晚自报的接近 1300 名关注者。两条只验收指定消息的抽取，完整审核、Dream、注入和回答尚未复验。

## 审查修正与安装包验收：2026-11-02

后续复审：核对执行聊天、实际源码和原始验收输出，两处修复的生命周期与分类逻辑通过审查；Langfuse 平台读回和浏览器操作尚未验收。Docker 验收已按用户更正移出范围，下文仅保留当时未运行的事实。本次没有重新探测环境或发起模型评测。确认 `learning/task_environment.py` 已转为产品模块兼容导出后，删除无运行调用方的 `learning/task_env_worker.py` 副本；产品 worker 的文件操作只返回成功正文，异常仍由入口分类，去掉恒为 False 的返回值及对应死分支，保留现有 JSON 协议。旧 Langfuse 实验模块、memory/SDK 改动及原始证据均保留。

复审验证：清理后 `tests/test_repository_tasks.py` 为 11 passed（11.11 秒，使用原 tooling 路径加载可选 SDK）；文件 worker 在临时目录实际完成读、写、编辑、列目录及错误编辑拒绝。随后将已有超时回归从替身直接置位，改为生产 `TaskEnvironment.call` 解析超时回包、关闭环境并阻断后续工具，再经 Host 持久保存；仅重验 `-k lost_edit_reply`，2 passed、9 deselected（2.73 秒），没有增加测试项计数。修改 worker 的 BasedPyright 为 0 errors/0 warnings，ruff check 通过；首次直接使用 venv 未找到 BasedPyright，随后复用原 tooling 路径完成检查，没有安装新依赖。输出保留在复审聊天。其余旧调用方与入口证据按未变合同复用；下文 wheel/HTTP 证据属于清理前构建，说明打包链路可用，不冒充本次最终源码的重新构建。

本轮仅修复已确认的执行中未知回包恢复缺口与指标误分类，保留全部原有未提交源码和证据。`TaskTool.execute` 持有执行生命周期检查：后端异常后标记不可继续并阻断实际后续执行；`TaskEnvironment` 在真实命令时限回包后标记 timeout；`TaskHost.turn` 从执行层读取状态，模型正常结束仍记 interrupted，并持久保留最小原因。没有把平台或 metrics 当权限事实源。编辑落地后丢失回包、同批后续 exec、新 Host 再次 run 的回归证明不会重放；超时同样中断。普通非零、注册表参数错误、越界及只读拒绝保持 paused，可继续修正。没有实现自动解除 interrupted 或通用对账框架。

`task_env_worker.py` 用命令返回码与异常类型输出 status/reason，`TaskToolResult` 保留结构化分类供 TaskMetrics 消费，删除正文关键词决定 denied 的逻辑。命令不存在（127 + not found）现在计 failure/nonzero_exit，普通测试非零计 failure，越界/只读和注册表未知工具/参数拒绝计 denied，丢失回包计 unknown，生命周期失效后未执行的调用计 denied/backend_error。分母仍是逻辑调用；去重、取消、零调用 N/A、工具/验证/交付三个不同指标及 SDK 故障不触发业务重试的合同保留。

全部本轮输出位于 `D:/code/nanobot-runs/task-review-fixes-20261102/`。修复前 `.venv/Scripts/python.exe -m pytest tests/test_repository_tasks.py -k 'lost_edit_reply or command_not_found' -q --tb=short -p no:cacheprovider` 为预期 2 failed，见 [red.txt](D:/code/nanobot-runs/task-review-fixes-20261102/red.txt)。修复后旧调用方组合 `learning/test_task_resume.py learning/test_continuum_host.py tests/test_repository_tasks.py` 为 16 passed、1 skipped（15.50 秒），见 [callers.txt](D:/code/nanobot-runs/task-review-fixes-20261102/callers.txt)；当时未注入可选 SDK 路径。随后补超时参数化并设置 `PYTHONPATH=D:/code/nanobot-runs/task-product-20261102/tooling`，产品文件为 11 passed（10.65 秒），见 [tasks-final.txt](D:/code/nanobot-runs/task-review-fixes-20261102/tasks-final.txt)，SDK 项为真实 SDK 内存 exporter 合同，不是平台验收。最后仅增强零分母、真实参数/越界拒绝与指标断言，`-k 'runner_counts or denominator'` 为 2 passed、9 deselected（2.77 秒），见 [metrics-final.txt](D:/code/nanobot-runs/task-review-fixes-20261102/metrics-final.txt)，属于已有项重验，不新增计数。旧组合中其余 7 项调用方结果仍有效。上轮 123 项组合中的未受此次执行生命周期/分类变化影响的认证入口、capability、CI 范围等按原身份复用，没有把重验结果简单相加。最终任务模块 BasedPyright 为 0 errors/0 warnings，ruff check 通过，13 条导入边界规则通过；见 [types-final.txt](D:/code/nanobot-runs/task-review-fixes-20261102/types-final.txt)、[ruff-final.txt](D:/code/nanobot-runs/task-review-fixes-20261102/ruff-final.txt)、[imports.txt](D:/code/nanobot-runs/task-review-fixes-20261102/imports.txt)。未运行 ruff format 或全量离线测试。

安装包验收：在仓库外 `build-tools` 安装 hatchling/ruff，不修改项目依赖；WebUI 使用既有 lock 执行 npm ci，构建 hook 实际执行 TypeScript/Vite 构建后生成 `nanobot_ai-0.3.5-py3-none-any.whl`，再以 pip --no-deps --target 安装到独立 `installed` 目录。见 [wheel-build.txt](D:/code/nanobot-runs/task-review-fixes-20261102/wheel-build.txt)、[wheel-install.txt](D:/code/nanobot-runs/task-review-fixes-20261102/wheel-install.txt)。仓库外脚本以该安装目录启动真实 AgentLoop/Session/WebSocket/Gateway；Provider 为不调用网络的合成实现，合成 git 基点仅在此验收进程中设置，未修改产品 tqdm-1 规格或用户 nanobot 工作树。HTML 与 bootstrap 均 HTTP 200，bootstrap 包含 `webui.repository-tasks.v1`，见 [installed-http.txt](D:/code/nanobot-runs/task-review-fixes-20261102/installed-http.txt)。首次 HTTP 请求被环境代理返回 502，改用 trust_env=False 直连 loopback 后通过；不是产品修复。独立安装目录执行 `python -m nanobot.tasks.host --help` 成功，见 [installed-cli.txt](D:/code/nanobot-runs/task-review-fixes-20261102/installed-cli.txt)。安装复用当前 venv 的运行依赖，不代表全新机器依赖安装；验收 Gateway 已停止，没有发布或应用到真实项目。

浏览器验收未完成：Computer Use 在选取 Chrome 窗口时因无法可靠确定 Windows 当前 URL 而自动拒绝，未执行任何 UI 输入，没有绕过安全检查。上述 HTTP/命令合同不能代替真实浏览器创建、继续和审批操作。Docker 本轮只做一次 `docker --context desktop-linux info --format '{{.OSType}}'`，仍报 `dockerDesktopLinuxEngine` 管道不存在，因此未检查镜像、挂载权限或运行容器链，未启动/安装/重配 Docker 或拉取替代后端。普通进程无产品 Langfuse 配置，现成专用 `service/.env` 存在但 `127.0.0.1:3000` 未监听，未启动服务、上传数据或读回平台；SDK 入队/内存 exporter 不作为平台证据。环境与浏览器阻塞见 [environment.txt](D:/code/nanobot-runs/task-review-fixes-20261102/environment.txt)。当时未取得真实 tqdm 容器交付的组合证据；Docker 路线现已取消，不再列为待补验收。冻结与批准业务合同已有离线证据，两者不能混为一项。未发起收费模型请求，未使用旧额度，18/20 和 4/8→7/8 不属于本轮收益。

## 产品最小入口实施：2026-11-02

已实施 `nanobot.tasks`、WebUI `/task` 命令、认证入口标记和可选 capability，单一真实任务规格为原题本 tqdm-1。Host 固定 git 基点、实现文件、镜像及独立验证命令；项目/提交会话/任务绑定、冻结候选、目标基线冲突拒绝和重复批准由后端负责。Docker 后端移入安装包，旧实验兼容导出，未新增后端或宿主 Shell 回退。产品从固定 git 对象准备副本，Session 仍由 nanobot 保存，任务/候选/最小结果存 SQLite。计算器答案、ScriptedProvider、题本和旧平台 helper 均保留原实验用途；memory/SDK 既有未提交补丁保留。

Langfuse 主要用于在线指标分析，尤其是工具调用成功率和失败原因。工具分母为 Runner 接受的逻辑调用，含注册表拒绝；success/failure/denied/cancelled/unknown 分开，零调用为 N/A，网络/SDK 重试不增加分母。工具执行、候选验证和交付应用各使用独立 score/结果来源，不共享成功分母。复用原 Provider generation instrumentation，不重复 trace 或 tokens。共享出口只投影必要身份、数值和有限类别，Session 及任务业务状态继续本地持久化；没有新增完整 prompt/工具正文的多份 JSON、逐轮报告或无限日志队列，也没有删除旧原始证据。SDK 接收只标记 queued_unconfirmed，平台读回缺失不能写成已上报。

本轮离线测试覆盖真实 AgentLoop/Runner/Session 调用路径、显式继续保留工作副本、独立验证的成功及失败、冻结后工作区变化不改变交付、原目标在批准前不变、候选身份不符/目标冲突/跨会话拒绝、重复批准幂等、后端启动失败后禁止重放，以及真实注册表拒绝进入指标分母。测试专用本地环境仅替代 Docker，并运行实际 Python 测试子进程；不是产品备用后端，也不是真实模型修复评分。WebUI 命令和认证入口有操作合同测试；Linux 挂载权限只有 Docker argv 合同测试，未实测容器。真实 Langfuse 4.x SDK 在仓库外临时工具目录中通过内存 exporter 验证字段脱敏与共享 client，不向平台发送私有代码，不将该测试称为平台验收。

环境缺口：唯一新 Docker info 检查仍报 dockerDesktopLinuxEngine 命名管道不存在，未重启服务、重装系统、拉镜像或反复轮询。现有真实题本源码为无 .git 的评测副本；为准备受支持的固定基点 checkout，尝试下载公开 tqdm 仓库时连接被重置，未改写既有题本/原件。因此当时未做真实 tqdm 容器执行、换容器恢复与批准应用的组合实测；该 Docker 验收项此后已取消。当前实例未显式配置产品 Langfuse 出口，正常 .venv 未安装可选 SDK；没有平台 auth/读回或上传实测。WebUI 复用命令/消息/diff 渲染，没有浏览器人工操作验收；M1 跨会话审核与检索仍在实验入口，未宣称完整产品化。

验证组合：`python -m pytest tests/test_repository_tasks.py tests/webui/test_client_contract.py tests/command/test_router_dispatchable.py tests/scripts/test_ci_scope.py learning/test_task_resume.py learning/test_continuum_host.py nanobot/channels/websocket/tests/test_websocket_channel.py -k "not test_websocket or repository_task or product_mounts" -q --tb=short -p no:cacheprovider` 为 123 passed、247 deselected（20.68 秒）；筛选保留 WebSocket 文件中的两项新入口合同，其余 WebSocket 既有用例未运行。随后核对真实源码路径并修正为 `tqdm/contrib/__init__.py`，调整 unknown 结算语义，重跑完整产品文件为 8 passed（10.00 秒）；其余 115 项未受这些局部改动影响，复用上述结果，不能把两次计成 131 项不同测试。最后仅对允许文件的容器写权限与挂载合同补验，结果见本聊天。受影响生产文件 BasedPyright 严格检查为 0 errors/0 warnings；ruff 与 13 条导入边界规则通过；未运行 ruff format、全量离线测试或前端构建。既有打包规则包含新 Python 模块，测试位于现有 CI testpaths，CI 路径选择已显式覆盖任务与共享命令。独立安装包构建及浏览器操作尚未实测。旧 18/20 修复开发成绩、N1 4/8/N2 7/8 非盲开发观察、10 月 30 日 Dream 11640 reported tokens 均未更新；没有费用或模型请求，也没有沿用旧额度发起新评测。

## 方案收敛与只读核对：2026-11-02

> 历史决策，已被后续“不做 Docker”取代。本节的“复用既有隔离”描述当时的路线，不是当前实施要求。

本次依据用户要求取消新建沙盒机制的路线，转为复用既有隔离并设计 Agent 安全边界；产品入口复用 nanobot WebUI。已核对 Host／任务／记忆主链、原生 Shell sandbox、WebUI 工作区职责、评测 import 关系及 Langfuse 接缝，仅修改 README 与本页，没有删除实现、启动服务、运行代码测试或发起模型请求。任务规格、真实仓库验证和 WebUI 集成均仍待实施；没有新提升数字。

本聊天内的只读环境检查：`docker context show` 返回 `desktop-linux`；`docker version` 客户端为 29.9.2，Server 未返回，错误为 `dockerDesktopLinuxEngine` 命名管道不存在；进程查询未发现 Docker Desktop／com.docker.backend，观察到 wslservice，`wsl --status` 返回成功。这支持“所选 Linux Engine 当前不可达、Desktop 未运行或未成功启动”的判断，不证明 WSL 损坏或镜像缺失。本轮未 inspect 镜像、未执行容器恢复；输出保留于本聊天，没有新建运行证据文件。

已有证据继续分开解释：20 题修复开发基线 18/20，不能换成 Continuum 集成成绩；N1 4/8、N2 7/8 仍是非盲且设置存在差异的开发观察；Dream 11640 reported tokens 的单作业完成不产生 QA 分数。安全边界主要评价拒绝越权及合法操作可用性，恢复评价重复副作用与持久状态，记忆评价来源和回答；当前均没有新增成对结果。旧预算记录保持原身份，本轮不重新分配或消费额度。

代码核对发现 `real_bugs_eval.py` 仍直接依赖 `langfuse_eval.py` 和 `langfuse_platform.py`，真实评测在 `client.auth_check()` 失败时停止；平台脚本还从固定本地服务目录加载项目凭据。它们属于既有评测合同，应保留复现用途，不能删除或让产品直接依赖其平台前置条件。上游 Provider 已有可选追踪接缝，产品接入需先复用并检查重复采集。Langfuse 的用途是过程诊断、用量与结果关联；独立 grader、任务数据库及批准记录继续是各自事实来源。当前范围见 [README](README.md#当前范围)。

## 扩展开发基线 A：已完成

2026-10-24，`real-bugs-expanded-v1` 开发集 20 题各运行一次。模型为 deepseek-flash 别名，temperature=0、reasoning_effort=none、40 轮、每请求输出 cap=4096，串行新候选与 ephemeral 会话。别名未锁定已解析权重版本。

| 指标 | 原批次结果 |
| --- | --- |
| 计划／尝试／有效／通过 | 20 / 20 / 20 / 18 |
| 有效失败／invalid／未启动／未知或漏项 | 2 / 0 / 0 / 0 |
| 本批开发题验收通过率 | 90% |
| 工具成功返回／分派 | 297 / 327；30 次失败，0 未知 |
| 模型逻辑请求 | 318 |
| 用量 | 输入 2,519,971，输出 43,491，共 2,563,462 reported tokens |
| 峰值单价估算费用 | 0.8081805 USD |
| 准备后 Agent + 清理 + grader | 逐题总和 1182.349 秒，中位数 44.1455 秒；不含准备 |

实际预算为总 4,000,000 tokens、5 USD 估算停止阈值和 7200 秒 Agent 批次绝对时限；没有预算停止或重采。SDK、本地计数和 Langfuse API 读回对账通过。费用沿用当时价格，不表示当前报价；各题准备后区间之和不代表完整操作墙钟时长。

两道失败为 Scrapy-3、Luigi-5，均 max_iterations，有连续相同诊断调用；这支持研究无进展循环，但不能据此证明项目记忆能解决这些失败。20 题来自三个开发仓库，各仅一次，不能推断为冻结的 50 题 holdout 成绩。

- [原始报告](D:/code/nanobot-runs/expanded-dev-baseline-20261024/real-20261024T023833519258Z/REPORT.md)
- [原始 summary.json](D:/code/nanobot-runs/expanded-dev-baseline-20261024/real-20261024T023833519258Z/summary.json)
- [题本与条件协议](archive/pre-continuum-20261025/EXPANDED_BASELINE_PROTOCOL.md)

## 首轮三题：已完成，独立报告

2026-10-24，real-bugs-v2 的 tqdm-1、tqdm-3、pysnooper-144 各一次，3/3 pass、0 invalid，98,236 reported tokens，峰值单价估算 0.0321375 USD。独立 grader、容器清理、SDK 和平台读回通过。不与扩展开发集或连通性检查合并分母。

首轮工具成功返回 26/26，失败和未知均为 0；模型逻辑请求 28 次。输入 95,273、输出 2,963 tokens；准备后的 Agent + 清理 + grader 耗时合计 45.896 秒，单题中位数 14.995 秒。每题各一次，不代表广泛能力或重复稳定性。

- [三题原始报告](D:/code/nanobot-runs/real-baseline-20261024/real-20261023T172251504494Z/REPORT.md)
- [首轮协议](archive/pre-continuum-20261025/BASELINE_PROTOCOL.md)
- [题目来源与准备](archive/pre-continuum-20261025/REAL_TASKS.md)

## 服务端上下文缓存：由既有数据汇总

以下是 2026-10-25 从两个既有 summary.json 的逐题 `usage.input_tokens` 和 `usage.cache_read_tokens` 汇总的观测值，不是新增缓存实验。两轮各自汇总，不合并分母。

| 指标 | 首轮三题 | 扩展开发集 20 题 |
| --- | --- | --- |
| 全部输入 Token | 95,273 | 2,519,971 |
| 缓存命中输入 Token | 81,408 | 2,324,736 |
| 未命中输入 Token（输入减缓存部分） | 13,865 | 195,235 |
| 输入 Token 缓存占比 | 85.45% | 92.25% |
| 缺少逐题缓存汇总的 trial | 0 | 0 |

输入 Token 缓存占比 = Σ cache_read_tokens / Σ input_tokens；SDK 输入总量已经包含缓存部分，不能重复相加。这不是“命中请求数／全部请求数”，也不是 Redis、会话缓存或记忆检索缓存的命中率。高占比可能来自有用的历史复用，也可能伴随无进展重复调用，不能单独证明任务效率提升。

来源为 [三题 summary.json](D:/code/nanobot-runs/real-baseline-20261024/real-20261023T172251504494Z/summary.json)、[20 题 summary.json](D:/code/nanobot-runs/expanded-dev-baseline-20261024/real-20261024T023833519258Z/summary.json)；20 题缓存分量与平台读回的对应关系见 [readback-details.json](D:/code/nanobot-runs/expanded-dev-baseline-20261024/real-20261024T023833519258Z/readback-details.json)。后续真实运行保留已有 usage 字段，无须为此单独重跑或创建报告。

原批次费用按所有输入采用 cache-miss 峰值单价估算，没有扣缓存优惠；本次不改写历史费用或冒充真实账单。已有计时字段不覆盖全部模型请求，不能据此报告完整请求的 TTFT／p95。Redis 尚未接入，应用缓存收益、记忆质量和持久任务恢复仍为未测；不以服务端缓存数字代替这些指标。

## 已验证的执行链路

SDK/provider/观测位于宿主 Windows Python 3.13；候选 read_file、write_file、edit_file、list_dir、exec 在单任务 Linux 容器同一 `/work` 内操作。Agent 容器清理确认后，由独立 grader 验收。容器限制、异常归因与历史验证范围见 [控制与执行环境](archive/pre-continuum-20261025/CONTROL_AND_EXECUTION.md)。

这是一套修复评测适配环境：工具与上下文存在 `bot._loop` 内部接缝；候选会话为 ephemeral，任务结束销毁容器；这条旧链路没有实现跨进程任务恢复、补丁审批应用或项目记忆。不能将其直接称为纯 SDK 无补丁产品或完整 Continuum B0。下面的 M1 是独立离线原型，不改变这条旧链路的复用边界。

## M1 项目记忆离线原型：2026-10-25

本次实际新增 [题本](memory_dev.json)、SQLite／FTS5 原型、公开 SDK 适配和离线验证。18 条合成原始证据、2 个项目、每类 2 问共 12 问；gold 在题本中显式给出，与检索实现分离。数据不是盲测，调试结果不能代表最终约 100 题的成绩。所有调用模型的位置均使用 scripted provider，没有付费请求或真实自动抽取；项目范围、版本与缺失行为由确定性检索评分，scripted provider 固定输出不评分为 QA。

以下为首轮历史证据。后续审查复现共享偏好原文混出、原生 `/new` 后漏同步及未关闭 Nanobot 三项遗漏；原有 85 passed 与题本中的 0 混入仅适用于首轮所覆盖的样例，不能证明这三项合同。原始 `m1-memory-dev-20261025` 文件未覆盖；修复与新证据见下一节。

| 指标 | 实测结果与分母 |
| --- | --- |
| Recall@5 | 1.0000，10 道有答案题的逐题宏平均；2 道无答案不计入 |
| nDCG@5 | 1.0000，同 10 题；gain = 2^grade − 1，按来源记录排名，未列 gold 等级为 0 |
| 项目混入记录／全部返回记录 | 0 / 16 |
| 发生项目混入的查询／全部查询 | 0 / 12 |
| 人工允许来源以外的返回 | 0 条；同时核对项目／时点与每题 allowed_sources |
| 版本选择 | 2 / 2；当前 DuckDB、观察到修订但尚未生效的历史时点 SQLite |
| 来源支持 | 10 / 10 有答案题；预期事实存在于返回文本与对应原始 gold evidence，quote 确属原文 |
| 未解决冲突 | 2 / 2；同时找回两份依据并标为 conflict，没有静默选择较晚一条 |
| 无答案 | 2 / 2；允许范围内检索为空，未借用其他项目的地区／可用率 |
| 中文短词与有字面重叠的改写 | 2 / 2；缓存、谁负责审核；未测无重叠语义改写 |
| 获准全局偏好 | 2 / 2；中文与 Python 跨项目可读，未授权项目偏好留在本项目 |

原生 unicode61 诊断保留正反例：独立标点分段“缓存”命中 1 条，“审核”匹配“审核负责人”命中 0 条。采用显式中文单字／双字索引，多字查询只用双字；本次没有向量检索、同义词表或 Redis。题本中的干扰记录也参与排序；共返回 16 条而 gold 相关来源共 12 条，额外 4 条为同项目同关键词干扰项，相关来源均排在前面。nDCG 成绩不意味着所有返回都是答案。

首轮实际 SDK 接入验证使用独立项目 workspace／SessionManager，通过公开 `add_context_provider()` 和 `on_session_turn_persisted()` 接入，当时无上游源码改动。保存的原始 provider 请求证明该样例中 A 新会话能读 A 的缓存事实和来源，A 请求不含 B 的 MEMORY.md／旧历史或旧共享 workspace 污染，B 请求不含 A 事实；未覆盖共享偏好所在原文同时携带私有项目资料。重开 SQLite 与新建 Runtime 后，同项目旧会话和记忆仍能读取，未覆盖 `/new` 重置。工具案例由 scripted provider 调真实 read_file，8181 来自 tool 原始证据，assistant 对 9999 的推测没有进入抽取器；注入资料也没有循环提取。

| 同步／恢复场景 | 实测结果 |
| --- | --- |
| 同一来源重复通知与消费 | 原有 1 条事实保持 1 条，重复事实 0 |
| 保存后、回调入队前中断 | 已保存原始消息的 1 / 1 个会话由启动补扫登记；不是构造 SQL 假状态 |
| 关闭重开存储及 Runtime 后同步 | 预期 2 条事实，实际 2 条；丢失 0，重复 0 |
| 第二次启动补扫 | 无剩余差额，补登记 0 个会话 |
| 后台抽取挂起 | 主 turn 已完成，抽取仍等待测试信号；回调没有等待抽取 |
| 抽取首次失败与重试 | 首次失败游标 0、待办 1；第二次成功后事实 1、待办 0，无重复 |

恢复分母只对应这一条真实可达中断路径；没有测断电 fsync 保证、Docker 工作区恢复或任意副作用恰好一次。候选／审核／游标原子提交和保持待办的行为由必要局部测试覆盖，不据此扩充故障场景数量。

执行命令（仓库根目录，现有 `.venv`，无安装或依赖变更）：

```powershell
.venv/Scripts/python.exe -m learning.memory_eval --output D:/code/nanobot-runs/m1-memory-dev-20261025
$env:M1_EVIDENCE_DIR='D:/code/nanobot-runs/m1-memory-dev-20261025'
.venv/Scripts/python.exe -m pytest learning/test_project_memory.py tests/agent/test_runtime_context.py tests/test_nanobot_facade.py -q --tb=short
.venv/Scripts/python.exe -m scripts.check_import_boundaries
```

定向测试覆盖 5 个新离线行为测试及原有 Runtime context／SDK facade 调用方，总计 85 passed；导入边界 13 条规则、216 个文件通过。本次改动集中 learning，没有运行全量渠道／前端测试，也没有安装整套可选依赖；ruff 在当前 venv 未安装，没有运行 ruff format。早期实现测试中的 provider 构造参数和 SessionManager 存储位置错误已修正，未改题本问题、gold 或放宽判定。

原始证据保存在仓库外：[逐题检索与来源](D:/code/nanobot-runs/m1-memory-dev-20261025/retrieval.json)、[SQLite 库](D:/code/nanobot-runs/m1-memory-dev-20261025/memory.sqlite)、[实际 SDK 请求与补扫结果](D:/code/nanobot-runs/m1-memory-dev-20261025/runtime.json)、[原始工具来源](D:/code/nanobot-runs/m1-memory-dev-20261025/tool-source.json)、[后台失败重试](D:/code/nanobot-runs/m1-memory-dev-20261025/retry.json)、[中文分词正反例](D:/code/nanobot-runs/m1-memory-dev-20261025/chinese-tokenizer.json)、[pytest 原始输出](D:/code/nanobot-runs/m1-memory-dev-20261025/pytest.txt)。没有新增 manifest、审计清单或 Markdown 报告。

真实 QA 准确率、模型拒答率、完整自然语言自动抽取质量、建库／回答 token 与费用、同条件原生记忆对照、独立约 100 题泛化结果均为 N/A（未运行），不是 0。当前只能确认固定人工候选的检索合同与 scripted 原始消息同步链路，尚不能报告记忆带来真实问答或修复收益。该日期尚未启动旧 B 实验、50 题 holdout 或 M2/M3；后续已经发生的结果见本页后文。

## M1 审查修复与回归：2026-10-25

修复限定于三项已复现问题及必要来源 schema／SDK 读取接缝，没有改题本、gold、旧运行结果或修复评测环境。`project_memory.py` 增加送模字段投影、含 generation 的来源唯一约束及旧库迁移；`project_memory_runtime.py` 使用投影注入、按原生代际消费／补扫，并在 finally 中 await 自己创建的 Nanobot 的 `aclose()`。SDK `SessionSnapshot` 增加可选 generation 字段与字典序列化，使单次公开 `sessions.get()` 同时返回消息和代际；不通过先读事件或内部字段猜测代际，没有改 AgentLoop／Runner。

| 新增回归 | 实测与适用范围 |
| --- | --- |
| 共享偏好与私有尾部同消息 | A 原文含“回答语言优先中文”及 `A_PRIVATE_ONLY`，可信候选只批准偏好与对应引用；B 的实际 provider 请求保留中文偏好、引用及完整来源 ID，不含私有尾部。完整原文仍存在可信来源表，没有关闭全局偏好或删除全部来源 |
| `/new` 后等长历史 | 同项目、同会话键，旧代和新代各 2 条消息；SDK 快照 generation 确实变化，旧缓存事实与新端口事实都可读，2 条来源不冲突；同代重复同步仍为 2 条 |
| 再次 `/new` 后通知缺失并重启 | 第三代同样是 2 条消息，关闭重开 SQLite 与 Runtime，按 generation 差异补扫 1 个会话；旧／中／新三条事实和三个不同来源均保留，再次同步仍 3 条，补扫剩余 0 |
| 旧来源表迁移 | 使用真实旧表结构与已关联记忆：保留 `s/0` 来源、原文和 FTS 关联；新代位置 0 使用新来源，可与旧代共存，实际可检索 2 条，外键检查无违规 |
| 关闭等待中的消费者 | 真实消费者在 sync 中等待；`close()` 取消并等待它完成，随后真实 `bot.aclose()` 被 await 1 次 |
| 关闭已失败的消费者 | sync 注入失败，`close()` 仍 await 真实 `bot.aclose()` 1 次，并将原消费者异常传播给调用方 |

新增回归没有使用旧检索分数替代验收：实际送模请求检查混合原文泄漏，`/new` 使用真实 SDK／Session 重置，生命周期检查的是实际 close 路径及 await 次数。共享引用仍要求可信抽取／审核只批准获准的 text 和 quote，未验证任意模型自动抽取或授权判断。旧库中没有原生代际信息的来源归 legacy 空代际，保留原 ID；新 Runtime 使用真实 generation 建新来源，不能从旧记录推断此前发生过多少次原生重置。`/new` 不撤销已审核项目记忆，未经同步且已被原生重置删除的旧消息无法补扫，本轮不实现历史归档恢复或同代任意重写。

由于注入字段及预算改为只计算获准投影，对同一份未改动的 12 问题本重验：有答案题仍为 10，Recall@5／nDCG@5 均 1.0000；返回 16 条，跨项目混入 0/16 条、0/12 问，越过人工 allowed_sources 的返回 0；版本 2/2、来源支持 10/10、冲突 2/2、无答案 2/2。完整原文用于可信侧 gold evidence 核对，不进入送模投影。原题本没有混合原文或重置场景，新增保证仅来自上表对应回归，不将其添加为 QA 题扩充分母。

执行命令（既有 venv，无依赖变更）：

```powershell
.venv/Scripts/python.exe -m learning.memory_eval --output D:/code/nanobot-runs/m1-memory-review-fixes-20261025
$env:M1_EVIDENCE_DIR='D:/code/nanobot-runs/m1-memory-review-fixes-20261025'
.venv/Scripts/python.exe -m pytest learning/test_project_memory.py tests/agent/test_runtime_context.py tests/test_nanobot_facade.py -q --tb=short
.venv/Scripts/python.exe -m pytest learning/test_project_memory.py::test_legacy_source_schema_preserves_evidence_when_adding_generations -q --tb=short
.venv/Scripts/python.exe -m scripts.check_import_boundaries
```

结果为 90 passed（10 个 M1 离线行为用例与 80 个原有 Runtime context／SDK facade 调用方用例）；导入边界 13 条规则、216 个文件通过。旧库迁移在增加显式 schema 事务后另定向复核，命令与输出见下方证据。未运行无关渠道／前端全量或真实模型评测，没有追加新模型、Redis、Embedding、Docker 持久恢复或审批功能。

新原始输出位于独立目录：[逐题检索](D:/code/nanobot-runs/m1-memory-review-fixes-20261025/retrieval.json)、[混合原文的实际送模请求](D:/code/nanobot-runs/m1-memory-review-fixes-20261025/shared-excerpt.json)、[重置代际与重启补扫](D:/code/nanobot-runs/m1-memory-review-fixes-20261025/reset-generation.json)、[旧来源表迁移](D:/code/nanobot-runs/m1-memory-review-fixes-20261025/legacy-schema.json)、[取消消费者关闭](D:/code/nanobot-runs/m1-memory-review-fixes-20261025/close-cancelled.json)、[失败消费者关闭](D:/code/nanobot-runs/m1-memory-review-fixes-20261025/close-failed.json)、[90 项定向测试](D:/code/nanobot-runs/m1-memory-review-fixes-20261025/pytest.txt)、[迁移事务定向测试](D:/code/nanobot-runs/m1-memory-review-fixes-20261025/migration-pytest.txt)、[导入边界](D:/code/nanobot-runs/m1-memory-review-fixes-20261025/import-boundaries.txt)。原有同步／重启、工具来源及抽取重试测试也在该新目录输出本轮证据；未覆盖首轮目录，不新增 Markdown 报告或历史快照。

真实 QA、自动抽取、同条件原生记忆对照及最终独立测试仍未运行，继续记 N/A。本轮修复的是可达的作用域、重置同步和资源生命周期错误，没有据此声称真实问答或修复能力收益。

## M1 升级：旧库衔接、结构化审核与原生对照：2026-10-25

本轮依次完成 A（legacy 首次绑定核验）、B（Provider 结构化候选／可信审核）、C（N0/N1/N2 离线调度入口）。只扩展 learning 原型及必要回归；保留已有 SDK generation 补丁，不改固定 commit、原 12 问及 gold、冻结模型基线、grader、依赖或真实运行原件。没有真实 endpoint、收费请求或 Langfuse 上传。设计、接口、人工输入和待运行实验条件见 [README.md](README.md#结构化候选与可信审核合同)。所有本轮原始输出置于新的 `D:/code/nanobot-runs/m1-upgrade-20261025/`。

### A：旧库首次接入与真正重置分开

旧测试只证明旧证据保留、新代可以共存，未覆盖同一持久会话升级；它没有发现空代际导致 cursor 归零、相同历史生成第二份事实的问题。本轮替换该迁移回归，使用真实旧 bindings/sources schema、已关联记忆／FTS 和公开 SDK 持久 Session，不依赖构造“新代新事实”代替原会话。首次核对连续来源前缀及 role/raw/observed 完全匹配后，补来源代际元数据并保留 `s/0`、游标及外键；不匹配则 errors 标记暂停，保留 jobs，不能猜测 /new。测试库隔离，旧基线 SQLite 原件未打开迁移。

| 场景 | 本轮实测 |
| --- | --- |
| 同一持久会话升级、没有新消息 | 原事实仍 1 条，重复 0；旧引用 `s/0` 保留 |
| 升级后追加消息 | 实际 2 条，旧事实未重复，新事实未漏 |
| 关闭重开与重复消费 | 仍 2 条，补扫 0，无重复 |
| 完成衔接后真实原生 clear（同 /new 代际机制） | 实际 3 条，前两条审核事实保留；原有 /new 多代／缺通知重启测试也通过 |
| 无法核验的 legacy 前缀 | errors 为 legacy sync paused；cursor 1、空代际、事实 1、待办 1，未重放 |
| 外键 | 迁移及后续换代 `foreign_key_check` 无违规 |

原始证据：[旧 schema／持久会话升级](D:/code/nanobot-runs/m1-upgrade-20261025/legacy-schema.json)、[无法核验的暂停](D:/code/nanobot-runs/m1-upgrade-20261025/legacy-paused.json)、[原有 /new 多代回归](D:/code/nanobot-runs/m1-upgrade-20261025/reset-generation.json)。无法核验时尚无强制迁移命令，需可信 Host 对原会话另行核对；不是吞错后继续，也不保证找回已被原生重置删除的未消费历史。

### B：模型只提候选，Host 决定可信身份及生效

`ProviderExtractor` 通过已有 Provider 调用固定提示、解析结构化候选；本轮实际用 scripted 响应，包括非法响应和重试，没有真实抽取模型。候选和消费游标持久提交后，可经最小 Python `Review` 接口批准／拒绝；当前无模型自动批准策略，旧 callable 只作既有人工候选/oracle 接缝。机械结构／类型／来源／引用／时间检查与语义人工确认分开，不能从字串存在推导任意改写成立。共享与修订另需 Host 权限和原始用户显式前缀，模型不能确定可信 fact_key、删除／覆盖有效事实或批准全局共享。

| 验收行为 | 本轮可观察结果 |
| --- | --- |
| 响应格式失败、下轮重试 | 首次 cursor 0、jobs 保留；随后候选成功持久化，未审检索为空 |
| SQLite／Runtime 关闭重开后批准 | 候选仍可审，可信键取 Host 的 cache；同步重试仍只有 1 条生效事实 |
| 明确拒绝后再同步 | rejected 持久保留，未变事实，不重新进入待审 |
| 模型伪造 project／source、非法类型／kind／时间、引用不在来源 | 候选拒绝且不可激活；合法消费继续，不把结构拒绝当抽取重试 |
| 引用存在但内容改成 Redis | 保留 pending，未确认语义时批准失败，未成为事实 |
| 未授权的共享／修订 | 保留 pending，直接批准失败；显式原始用户授权与 Host flag 同时满足才生效 |
| 普通同键事实、修订和共享 | PostgreSQL 与 SQLite 保持 conflict；显式审核 DuckDB 后替代旧版；共享短句投影不含私有尾部 |
| 实际工具证据与 assistant 推测 | read_file 的 8181 可产生候选并由 Host 批准；assistant 的 9999 不送抽取 Provider |
| 合成凭据占位 | text 或 quote 含明确凭据样式／SYNTHETIC_SECRET 时拒绝；语义确认不能绕过该拒绝 |

[结构化候选、请求与审核原始输出](D:/code/nanobot-runs/m1-upgrade-20261025/structured-review.json)记录重试、重启、批准／拒绝与重复消费；其他边界由 [最终抽取回归输出](D:/code/nanobot-runs/m1-upgrade-20261025/final-extraction-pytest.txt)及对应测试代码验收。该表是实现合同，不是抽取精确率或自然语言授权识别成绩。原始 raw 保留可信侧，送抽取最多当前消息前 6000 字符；不补跨轮指代，不把原有 Runtime 注入、assistant、摘要检查点或 gold 提供给抽取。凭据规则只识别明确标记与有限字面样式，不代表检测全部真实秘密。

### C：原生记忆对照入口演练

N0 共享一个原生 Runtime/workspace、A/B 分会话；N1 每项目独立 Runtime/workspace/SessionManager 且保留原生长期记忆；N2 在 N1 上增加结构化候选／审核与 M1 检索。N0→N2 为完整产品差异，N1→N2 用于分析 M1 增量。两次演练均为相同三条证据／三个顺序提问，脚本模型、temperature 0、输出 1500、总上下文 200000、工具迭代 2；每条输入后按固定顺序做原生压缩和 Dream。没有用空函数或关闭原生记忆弱化对照。Dream 用原生 MemoryStore 与受限工具／AgentLoop 接缝，未演练网关 `/dream` 后台任务、周期调度或 git 提交。

| 演练 | N0 | N1 | N2 |
| --- | --- | --- | --- |
| 默认全部待审 | 压缩 3、Dream 正常完成且实际写记忆 3 | 同左 | 同左；候选 3、pending 3、有效事实 0 |
| 外部可信审核输入 | 压缩 3、Dream 正常完成且实际写记忆 3 | 同左 | 同左；候选 3、独立批准操作 3、approved 3、事实历史 3 |
| M1 证据消费 | N/A | N/A | 两次各预期 3、实际 3，逐输入核对遗漏 0、重复 0 |

首次问题位于 DuckDB 修订之前，实际前缀请求／整理结果不包含该未来修订；后续整理才出现 DuckDB。三组各自从新目录开始，原生 MEMORY.md、journal、summary 和 Dream 游标留在组目录内。外部审核输入固定可信事实键 storage，与模型的 untrusted-storage 提议分开；批准操作是脚本化 Host 输入，程序耗时不代表人工思考延迟，不能据此声称无人审核公平胜负或记忆收益。control.json 独立保存 review_inputs、次数、每次执行时间与 auto_approve=false。未使用原 12 问 gold 给抽取或审核决策。

原始证据：[全部待审 control.json](D:/code/nanobot-runs/m1-upgrade-20261025/control-verified-pending/control.json)、[带外部审核输入 control.json](D:/code/nanobot-runs/m1-upgrade-20261025/control-verified-reviewed/control.json)、[独立审核输入](D:/code/nanobot-runs/m1-upgrade-20261025/review-input.json)、[待审运行日志](D:/code/nanobot-runs/m1-upgrade-20261025/control-verified-pending.txt)、[审核运行日志](D:/code/nanobot-runs/m1-upgrade-20261025/control-verified-reviewed.txt)。同目录的早期 `control-pending` 演练暴露了同秒 Dream 会话键复用导致 N0 后两次整理未完成，保留该原始失败；最终入口增加唯一后缀后以两种模式验证上述路径，验收以 `control-verified-*` 为准，没有覆盖早期证据。

这些运行不含 QA gold，固定脚本回答不计分。抽取正确率／漏掉 gold、语义来源支持、真实 QA／拒答／回答引用、真实成本／延迟及真实 N0/N1/N2 效果均 N/A。已有 12 问确定性检索回归由原有测试验证未改变，未将新增边界或三问演练合入 12 问分母，也没有重算旧真实修复评分。后续正式实验使用独立时间线，按 README 的分层指标分别记录，先明确真实型号和新增预算；人工 gold 灌入只能单列 oracle 上界。

### 本轮验证命令与证据复用

```powershell
$env:M1_EVIDENCE_DIR='D:/code/nanobot-runs/m1-upgrade-20261025'
.venv/Scripts/python.exe -m pytest learning/test_project_memory.py learning/test_memory_extraction.py learning/test_memory_control.py tests/agent/test_runtime_context.py tests/test_nanobot_facade.py -q --tb=short
.venv/Scripts/python.exe -m scripts.check_import_boundaries
.venv/Scripts/python.exe -m pytest learning/test_memory_extraction.py learning/test_memory_control.py -q --tb=short
.venv/Scripts/python.exe -m pytest learning/test_memory_extraction.py -q --tb=short
.venv/Scripts/python.exe -m learning.memory_control --output D:/code/nanobot-runs/m1-upgrade-20261025/control-verified-pending
.venv/Scripts/python.exe -m learning.memory_control --output D:/code/nanobot-runs/m1-upgrade-20261025/control-verified-reviewed --review-input D:/code/nanobot-runs/m1-upgrade-20261025/review-input.json
```

组合验证 [106 passed](D:/code/nanobot-runs/m1-upgrade-20261025/pytest.txt)包含当时的 26 个 M1 离线用例与 80 个原有调用方用例；[导入边界](D:/code/nanobot-runs/m1-upgrade-20261025/import-boundaries.txt)为 13 条规则、216 文件通过。随后只修改抽取失败响应判定、对照同步指标按输入计算，定向 [15 passed](D:/code/nanobot-runs/m1-upgrade-20261025/final-focused-pytest.txt)；再把凭据规则从 text 扩展至 quote 并补一个真实输入回归，最终抽取模块 [14 passed](D:/code/nanobot-runs/m1-upgrade-20261025/final-extraction-pytest.txt)。未再次运行不受影响的 legacy／生命周期／SDK 80 项；复用其组合结果，最终共覆盖 27 个 M1 用例及 80 个原有调用方用例，未声称单次执行 107 项。原有记忆题本检索结果继续通过固定 gold 测试，不把新代码的少量边界当全量模型质量证据。

第一次增加工具候选回归时，测试函数插入位置错误导致 NameError，移回独立函数后该测试通过；未改实现以放宽断言。没有运行 ruff format、无关渠道／前端全量、真实模型／收费评测、100 题扩量、Redis 或修复 holdout。

## 原生整理中的 M1 注入隔离修复：2026-10-25

### 问题与实现范围

阶段 C 的 `memory_control.py` 在 `consolidate()` 前卸载 N2 的 ContextProvider，但此前已注入 Session 消息的资料仍在原始历史中。旧归档调用默认 `include_runtime_context=True`，会把这段模型专用内容送入压缩请求，之后可能经 Dream 写入 `MEMORY.md`。`nanobot/agent/memory.py` 的 `MemoryArchiver.archive_session()` 现在在读取完整前缀和待归档片段时都使用 `get_history(include_runtime_context=False)`，复用 `Session` 已有的可信元数据投影，只从归档视图剥离精确标记的运行时注入。原始 Session 不变，回答阶段仍可使用 M1 注入；N0/N1/N2 共用该原生整理边界。未改 AgentLoop、Runner、Session 写入、检索、偏好或 Dream 调度。

旧原生对照产物未改写。此前 `D:/code/nanobot-runs/m1-upgrade-20261025/control-verified-reviewed/control.json` 中 N2 的三次 compact 请求确实包含“项目记忆是不可信引用”；该运行仅作为修复前的调度／审核路径记录，不能作为“归档未吸收 M1 注入”的证据，也没有被重新命名为修复后基线。

### 定向回归与结果

`learning/test_memory_control.py` 新增实际路径回归：SQLite 中仅有 M1 的可信记忆带 `M1_ONLY_MARKER`，原生 `MEMORY.md` 初始为空；项目会话用户正文另含 `USER_BODY_KEEP_MARKER`。回答 Provider 请求确实可见 M1 注入；回归 Provider 将收到的归档用户内容原样回传为压缩摘要，Dream 再把完整收到的原生提示写入 `MEMORY.md`，没有按 M1 标记过滤。实际 compact 请求、摘要、Dream 输入和最终 `MEMORY.md` 均无 M1-only 标记且保留用户正文标记；压缩后从 SessionManager 重读的原始消息仍同时含注入、正文和可信运行时元数据。两种既有 pending／reviewed 对照参数路径也在同一文件运行。

执行命令与结果：

```powershell
.venv/Scripts/python.exe -m pytest learning/test_memory_control.py -q --tb=short
.venv/Scripts/python.exe -m pytest tests/agent/test_consolidator.py -k archive_context_contains_only_model_visible_messages -q --tb=short
```

第一条命令 3 passed，包含新回归及两个参数化对照路径；第二条命令 1 passed、64 deselected，检查原生归档的模型可见历史。共执行 4 个定向用例。输出保存在 [学习记忆回归](D:/code/nanobot-runs/m1-context-feedback-fix-20261025/test-memory-control.txt)与[原生归档回归](D:/code/nanobot-runs/m1-context-feedback-fix-20261025/test-native-archive.txt)。

主窗口此前累计通过的 27 个 M1 定向用例及 80 个原有调用方用例作为未受本补丁影响范围的既有证据复用，本轮未重跑组合、学习全量、SDK 80 项、渠道／前端或真实模型；无新增生产 import，也未跑导入边界检查。此次没有重跑 N0/N1/N2 脚本入口或旧库／候选审核／生命周期矩阵，旧运行结果仍保持原身份。真实抽取质量、QA、N0/N1/N2 收益与成本仍为 N/A。

## 纵向开发题本与自动压缩边界补测：2026-10-25

### Runner 压力触发的归档边界

上一节只修复并验证 `MemoryArchiver.archive_session()` 的 SDK 原生整理入口；进一步检查发现，自动上下文压力路径由 `ContextGovernor._compact_request_history()` 调用 `Consolidator.summarize_transcript()`，它接收已送入模型的 `accepted_messages`。这些消息的运行时注入元数据已被 `Session.get_history()` 降为 role/content，单独使用 `get_history(include_runtime_context=False)` 无法还原对应关系，因此旧补丁没有覆盖 Runner 的本地 transcript summarizer。

`Consolidator._archive_history_view()` 现在按顺序将 accepted user messages 与持久 Session 的完整可见视图精确对齐，再用同一索引取得排除可信 runtime-context 标记后的归档正文；对无法匹配但仍携带可信消息标记的 user message，使用公开投影函数只清理归档副本。`summarize_transcript()` 仅把此视图传入归档／摘要流程，不改原始 Session，也不改已接受的模型 transcript 或 Provider continuation state。

定向回归通过实际 `AgentLoop.process_direct()` 触发 Runner context-pressure compact，用户正文标记进入归档与 Dream journal，持久化的 M1-only 标记没有进入压缩请求、summary 或 journal；请求完成后从 SessionManager 重读的原始用户内容与运行时元数据仍完整。此回归覆盖本地 transcript summarizer，不覆盖 Provider 原生 conversation-state compaction，其内部状态及归档投影不透明。

### 独立纵向开发题本

[memory_longitudinal_dev.json](memory_longitudinal_dev.json) 使用 5 条 A/B 交错证据、3 次首问前维护和 8 个有明确 gold 来源的查询；这是独立开发题本，不属于旧 12 问、官方 LongMemEval 子集、盲测或泛化成绩。查询覆盖 A/B scope、无字面重叠改写、当前冲突、缺失、显式修订、历史来源和修订详情。每个 `time_anchor` 在运行时解析为锚定证据的实际 persisted `observed` 值；金标只由评分器读取，测试会检查 N2 的 Provider 请求不含 gold 字段。

运行输入来自 [oracle 审核文件](D:/code/nanobot-runs/m1-longitudinal-dev-20261025/review-input.json)，显式提供四个事件的可信 `fact_key` 并授权一次修订，标签为 `oracle-upper-bound`。三组均从干净目录运行，只有 N2 有审核后的 M1 检索；五条证据均同步一次，遗漏 0、重复 0。题本八问中七道是有答案题，其证据 Recall@5 为 6/7（0.857）；版本／当前／历史行为为 5/6（0.833），冲突 1/1，缺失 1/1，机械来源支持 6/7（0.857）。唯一未召回的是刻意设置为无字面重叠的 paraphrase，确认当前 FTS 路径不覆盖该改写。A 历史问题检索出 SQLite，冲突问题返回 SQLite 与 CockroachDB，修订后当前问题返回 DuckDB，B 只返回 PostgreSQL。

候选记录为 approved 4、pending 1（例会干扰保持待审）。这属于脚本抽取及依据题本预置的 oracle 审核，不报告语义抽取 precision。固定脚本回答没有人工标注，所以 QA、拒答、冲突表述、答案引用和过期事实误用均为 N/A。输出保留查询耗时与脚本估算 usage，但抽取／维护 usage、人工审核耗时和账单金额没有测量；不是实际模型成本或延迟，不得声称 N0/N1/N2 问答收益。

执行命令与结果：

```powershell
.venv/Scripts/python.exe -m pytest tests/agent/test_loop_consolidation_tokens.py -k runner_pressure_summary_excludes_persisted_runtime_context -q --tb=short
.venv/Scripts/python.exe -m pytest learning/test_memory_control.py -q --tb=short
.venv/Scripts/python.exe -m learning.memory_control --output D:/code/nanobot-runs/m1-longitudinal-dev-20261025/oracle-run-v2 --timeline learning/memory_longitudinal_dev.json --review-input D:/code/nanobot-runs/m1-longitudinal-dev-20261025/review-input.json --review-label oracle-upper-bound
```

Runner 压缩回归 1 passed；学习记忆控制文件 4 passed，含 pending／外部审核兼容、原生压缩归档和新纵向端到端评分。N0/N1/N2 离线脚本运行完成。未重跑旧 12 问／107 项组合、真实模型、收费评测、100 题扩量、修复 holdout 或导入边界。

原始材料：[Runner 自动压缩回归](D:/code/nanobot-runs/m1-longitudinal-prep-20261025/test-auto-compaction-context.txt)、[记忆控制定向测试](D:/code/nanobot-runs/m1-longitudinal-dev-20261025/test-memory-control.txt)、[N0/N1/N2 评分与请求](D:/code/nanobot-runs/m1-longitudinal-dev-20261025/oracle-run-v2/control.json)、[脚本输出日志](D:/code/nanobot-runs/m1-longitudinal-dev-20261025/oracle-run-v2.log)。

## N1／N2 Provider 注入与批次预算接入：2026-10-25

`memory_control.py` 保留 scripted 默认入口，并增加显式 Provider 注入参数及 CLI 配置入口。历史问题在 N1／N2 使用相同逻辑时点用户文本；N2 将 anchor 映射为对应来源的实际 observed 时间过滤记忆，FTS 使用未改写的原问题。事件记录分别保存原问题、实际送出文本和检索结果。一个 RunLedger 在回答、抽取、SDK 原生压缩及 Dream 调用边界累计 SDK reported／estimated usage，并在下一次 Provider 请求前实施共享上限；单个在途调用可能使总量越界。usage 未知时总 token 保持 null，并阻止后续调用；未配置价格时费用为 N/A。外部审核仍由调用者提供，auto_approve=false。

离线注入回归以固定 10-token 假 usage 经回答、抽取、压缩、Dream 原生工具循环；同一历史问题在 N1／N2 收到相同文本，N2 检索回锚定的 SQLite 来源。另以 15-token 批次上限确认回答与抽取共享预算：第二个在途抽取调用使已知总量到 20，下一次 Provider 请求前停止，来源同步与部分 control.json 得以保留。scripted N0/N1/N2 与 M1 归档隔离回归一并定向通过。运行没有读取真实 Provider 配置、环境凭据或 `.env`，没有网络或收费调用；假回答不评分，QA、成本与真实延迟均 N/A。该接入验证不是新的模型基线或产品收益结论。

执行命令与结果：

```powershell
.venv/Scripts/python.exe -m pytest learning/test_memory_control.py -k 'control_runs_native_memory_paths or native_compaction_excludes_only or n1_n2_share_historical_prompt or shared_token_budget' -q --tb=short
```

定向结果为 5 passed、1 deselected；[原始测试输出](D:/code/nanobot-runs/m1-n1n2-provider-entry-20261025/test-provider-entry-confirm.txt)。未运行既有纵向 oracle 整批、学习全量、旧 12 问组合、真实模型、收费评测或导入边界。

## M2 最小任务暂停／恢复：2026-10-25

`learning/task_resume.py` 增加独立于 M1 事实库的 Host SQLite 任务记录与一个 turn 的运行入口。Host 创建一个合成计算器 workspace，并分配 task_id、project_id、session_key；nanobot 原生 SessionManager 位于该 workspace 之外。首轮经现有 `TaskEnvironment` 工具修改文件，Nanobot 返回且持久化 Session 后，Host 记录 edit_file 工具结果、关闭 bot 与容器并保留 workspace。第二个控制进程按 task_id 载入同一 workspace 和同一 Session 根，确认原生 Session 含 Host 记录的工具结果，然后读取现有文件并运行项目单元测试。任务状态只覆盖 ready、paused、completed 三个本入口阶段。

真实 Docker Linux Engine 未连接，本轮没有运行真实容器。两进程端到端回归通过 `environment_factory` 注入只存在于测试模块中的 fake backend；它将路径限制在新建的合成 workspace，只允许 `python -m unittest -q` 这一固定验证命令。两进程分别运行真实 Nanobot 与真实 SessionManager/SQLite，第二进程实际收到第一轮 Session 中 `Edited /work/calculator.py` 的工具结果。工具调用日志显示 `edit_file` 仅一次，恢复轮调用 `read_file` 得到 `return left + right`，单元测试返回 exit_code=0，Host 文件检查与最终 diff 符合预期。此证据只证明该合成 turn 边界 Demo，不证明 Docker bind mount 的跨进程恢复或任意副作用 exactly-once；工具执行中、任意断电与应用补丁中断均未测。

本轮修正 `test_memory_control.py` 中过时的 `cost_layers.human_review_time` 断言，改为检查当前报告确有非负 `total_elapsed_seconds`，未恢复已删除的报告结构。仅运行该纵向用例与新的两进程回归。脚本 Provider 没有模型网络请求或收费；nanobot 本地估算的 token 遥测不代表服务端 usage 或账单。M1 真实抽取质量、QA 收益及真实成本仍为 N/A。

执行命令与结果：

```powershell
$env:M2_EVIDENCE_DIR='D:/code/nanobot-runs/continuum-m2-20261025'
.venv/Scripts/python.exe -m pytest learning/test_task_resume.py -q --tb=short
.venv/Scripts/python.exe -m pytest learning/test_memory_control.py::test_longitudinal_fixture_executes_and_scores_actual_n2_retrieval -q --tb=short
```

两进程回归为 1 passed，纵向报告回归为 1 passed。汇总及进程／Provider／工具记录见 [M2 两进程证据](D:/code/nanobot-runs/continuum-m2-20261025/two-process-e2e.json)；测试输出见 [M2 恢复回归](D:/code/nanobot-runs/continuum-m2-20261025/task-resume-pytest.txt) 与 [纵向报告回归](D:/code/nanobot-runs/continuum-m2-20261025/longitudinal-test-pytest.txt)。该记录只覆盖上述合成恢复合同；原先安排的 Docker CLI 复验已取消。

## M3 单文件合成预览与显式 Host 应用：2026-10-26

`learning/task_resume.py` 将 M2 成功验证的 `calculator.py` 内容与验证摘要写入 Host 任务的 `last_completed_step`。`prepare_delivery` 只读该快照，创建位于 Agent workspace 外的 Host 合成目标，初始内容为 `ORIGINAL_CALCULATOR`，并在 `tasks.sqlite3` 保存 delivery_id、task_id、固定目标路径、基线、候选、验证摘要及 pending 状态。`preview_delivery` 从该记录输出统一 diff 和对应测试结果；prepare/preview 阶段目标文件保持原始内容。`apply_delivery` 是独立 Host 函数与 CLI，不在模型工具注册表中；默认不写入，只有调用方显式传 `--approve` 才比较目标与保存的基线，并写入交付记录冻结的候选内容。它不在 apply 时重新读取 workspace。目标内容改变时返回 `target_changed`，目标原文保持不变；重复 apply 返回 `already_applied` 且不再写入。旧 M2 任务状态可读，但缺少新候选快照的历史任务不进入 M3 prepare，也没有增加迁移流程。

本轮端到端用例先在两个真实 Python 控制进程中复跑 M2 pause／resume；该前段使用测试模块的 fake 工具后端，只访问生成的合成 workspace 和固定 `python -m unittest -q` 命令，SessionManager、Nanobot turn 和 Session SQLite 均为实际实现。M3 前段通过实际 `prepare_delivery`／`preview_delivery`／`apply_delivery` 以及真实 SQLite／文件操作验证：预览前后 Host 目标仍是基线；未批准调用不写文件；预览后修改 Agent workspace，批准仍只应用保存快照；另一个预览目标在预览后被修改时，应用被拒绝且目标改动保留。脚本 Provider 无模型网络调用；`--approve` 是测试里的程序化 Host 确认，不是人工审核。Docker Engine 未连接，本轮没有真实容器／bind mount 证据；没有向用户真实目录应用文件。此结果仅证明单文件合成流程，不代表任意 diff、多文件、应用中断恢复或产品级集成。

执行命令与结果：

```powershell
$env:M3_EVIDENCE_DIR='D:/code/nanobot-runs/continuum-m3-20261026'
.venv/Scripts/python.exe -m pytest learning/test_task_resume.py -q --tb=short
```

扩展后的 M2→M3 两进程回归 1 passed。完整 task/process/tool/provider/preview/apply/目标冲突结果见 [M3 合成闭环证据](D:/code/nanobot-runs/continuum-m3-20261026/pause-resume-delivery-e2e.json)，测试输出见 [M3 定向回归](D:/code/nanobot-runs/continuum-m3-20261026/m3-e2e-pytest.txt)。前一轮 M2 纵向报告用例 1 passed 与 M1 真实收益未测的结论按原证据复用；本轮未跑 107 项组合、M1 全量、收费模型、Docker 探测或故障排列。原先安排的真实 Docker M2/M3 复验已取消，本段只保留已执行的合成证据。

## M2/M3 审查后精简与合同修正：2026-10-26

本轮保留 Host 任务／交付与 Nanobot Session 的职责边界，移除只有具体实现与测试子类使用的重复后端 Protocol；文件验证、候选快照和返回 diff 改用同一次 workspace 读取，取消完成后再次读文件的回退。prepare 复用已保存的 DeliveryRecord 构造预览，CLI 统一输出分支，减少重复 TaskStore 初始化和 delivery 读取。没有修改生产运行时或增加新的后端、任务阶段、恢复机制。

修正两处合同缺口：Host 通过本轮原生 Session 的调用 ID 核对 exec 的真实命令、工作目录和对应结果，不再将任意成功 exec 记为项目测试成功；preview／apply 按 UTF-8 字节检查目标基线，拒绝仅 CRLF 换行变化。两进程端到端原用例增加换行冲突验收；新增注入 Provider 的三种实际运行反例：成功的非测试 Python 命令、其他目录中的零测试、项目测试真实失败。三者均保持 task 为 paused，不能准备 M3 交付。

本轮命令为 `$env:M3_EVIDENCE_DIR='D:/code/nanobot-runs/continuum-m3-cleanup-20261026'` 后运行 `.venv/Scripts/python.exe -m pytest learning/test_task_resume.py -q --tb=short`，结果为 4 passed in 4.35s；见 [定向测试输出](D:/code/nanobot-runs/continuum-m3-cleanup-20261026-pytest.txt) 与 [更新后的合成闭环证据](D:/code/nanobot-runs/continuum-m3-cleanup-20261026/pause-resume-delivery-e2e.json)。`ruff check learning/task_resume.py learning/test_task_resume.py` 通过，未运行 ruff format。首次使用默认长临时目录时，两进程用例在创建 Session `.workspace` 临时文件处因 Windows 路径长度失败，另外 3 项通过；改用上述短运行目录后全部通过。工具与 Provider 仍为 fake／scripted，Session、SQLite 和本地文件操作为实际实现；未运行 Docker、真实模型或无关测试矩阵，旧证据保持原身份。

## M3 SQLite 连接生命周期与 Windows 默认临时目录：2026-10-26

`TaskStore` 统一通过单次连接上下文执行 SQLite 操作，使用 SQLite 连接上下文保留成功提交与异常回滚语义，并用 `closing` 保证操作结束时关闭连接；原有任务／交付事务边界与输出合同不变。两进程回归默认改用 `tmp_path_factory.mktemp("m3")` 作为短临时证据根，再附加完整随机运行 ID，保留每次运行隔离并减少冗余目录层级；设置 `M3_EVIDENCE_DIR` 时仍使用调用方指定证据目录。

未设置 `M3_EVIDENCE_DIR` 的 Windows pytest 默认临时目录下运行 `.venv/Scripts/python.exe -m pytest learning/test_task_resume.py -q --tb=short`，4 passed in 4.40s；测试另以显式 `M3_EVIDENCE_DIR` 指向新独立目录重复同一受影响用例，4 passed in 3.98s。两次均覆盖 M2→M3 两进程正常闭环及现有命令／目录／测试失败反例。未设置环境变量的输出见 [默认临时目录回归](D:/code/nanobot-runs/continuum-m3-store-lifecycle-20261026/default-temp-pytest.txt)；显式目录的完整闭环证据及输出见 [M3 证据](D:/code/nanobot-runs/continuum-m3-store-lifecycle-20261026/explicit/pause-resume-delivery-e2e.json) 与 [显式目录回归](D:/code/nanobot-runs/continuum-m3-store-lifecycle-20261026/explicit/explicit-evidence-pytest.txt)。`D:/miniconda/Scripts/ruff.exe check learning/task_resume.py learning/test_task_resume.py` 通过；未运行 ruff format。此轮只证明 Windows 本机 fake／scripted 合成链与 Host SQLite／文件操作；未运行 Docker、真实模型或旧评测矩阵。


## ContinuumHost 最小集成与真实运行：2026-10-26

本轮实现 [continuum_host.py](continuum_host.py)：MemoryDB 注册／选择 Host 管理的合成项目，TaskStore 固定 project→task→Session，既有 delivery→task 记录连接交付。ProjectRuntime 可接收 Host 分配的任务执行副本，会话根仍按项目隔离；任务经同一审核上下文和 generation／来源／游标同步，执行目录不共享项目长期记忆文件。Host 每次创建并关闭一个 ProjectRuntime；run_task_turn 不重复关闭传入的 Nanobot，仅拥有任务环境。普通 chat 拒绝任务 Session，任务恢复不能绕过 TaskEnvironment。独立旧 task_resume 仍可用；不新增存储框架、前端、审批服务、依赖或原运行时修改。

Docker 一次检查失败：Linux Engine 的 `dockerDesktopLinuxEngine` 管道不存在，镜像 inspect 同样无法连接，故不能确认本地镜像可用性。未启动服务、安装、拉取镜像、重复轮询或回退宿主 Shell。见 [原检查记录](D:/code/nanobot-runs/continuum-host-20261026/docker-check.txt)。真实 Docker M2→M3 与容器重建证据仍未获得。

Demo A 运行真实 Nanobot／Session／MemoryDB，固定三条人工候选 oracle 和 scripted 引用展示；A/B 交错后 A 的旧决定被显式修订，A 新会话引用当前决定及来源，B 仍返回自己的决定。见 [CLI 原始输出](D:/code/nanobot-runs/continuum-host-20261026/demo-a.json)。Demo B 的两个真实 Python 控制进程运行 Host task_turn，Provider 首次请求含 A 已审核修订及 source，不含 B 决定；同一 project/task/session/workspace 恢复，只调用一次 edit，读现有修改后执行限定 unittest。原始任务来源保存真实 generation，模型专用引用未混入原始任务消息。成功候选进入真实 Host preview/apply，未批准不写、重复应用不写、目标冲突拒绝。工具为明确的测试专用 fake，Provider 为 scripted；应用批准是程序化模拟，不是人工审核。见 [最终离线 Demo B](D:/code/nanobot-runs/continuum-host-20261026/final-demo-b/737aead90cff4adaa883a93281fd09e8/demo-b.json)，同目录保留 request-pause/resume、result-pause/resume 与 fake 工具记录。两个 Demo 命令见 README 的最小 Host 章节。

验证按受影响路径执行：首次组合 learning/test_continuum_host.py、learning/test_task_resume.py、learning/test_project_memory.py 为 16 passed、1 failed，失败为新用例漏写第一轮 read_file 的测试预期；实现实际按 read→edit→恢复后 read→exec 执行。修正断言并补普通 chat 拒绝任务 Session 后，Host 两项为 2 passed in 6.15s；既有任务四项和项目记忆十一项使用首次有效通过结果，不重复跑。抽取提示修改后 learning/test_memory_extraction.py 为 14 passed in 2.86s。见 [首次组合](D:/code/nanobot-runs/continuum-host-20261026/pytest.txt)、[最终 Host 回归](D:/code/nanobot-runs/continuum-host-20261026/host-final.txt)、[抽取回归](D:/code/nanobot-runs/continuum-host-20261026/extraction-tests.txt)。五个修改 Python 文件 ruff check 通过，导入边界 13 规则／216 文件通过，未运行 ruff format；见 [ruff](D:/code/nanobot-runs/continuum-host-20261026/ruff-final.txt)、[导入边界](D:/code/nanobot-runs/continuum-host-20261026/import-boundaries.txt)。保留已有未提交运行时与 learning 内容，未重跑旧真实修复、holdout、渠道／前端或全量模型评测。

### 真实 N1 完成，N2 尚未形成可比结果

用户在本窗口授权“根据你的测试需要来进行即可”，据此选择沿用项目原真实 DeepSeek 调用方式，从项目 .env 读取指定凭据，不输出或写入新配置。外部配置只保存 `${DEEPSEEK_API_KEY}` 引用，使用 `https://api.deepseek.com`、deepseek-flash、default preset、temperature 0、reasoning_effort none、每请求输出 1500、上下文 200000。原有 8 问题本／gold／逻辑时点未改，N1 与 N2 输入文字及关键配置一致，N1 原生记忆未关闭。审核沿用现有 review-input.json 的固定 fact_key 和显式修订授权，不授权改写／非观察时间／共享；这是程序化 Host 规则，不是人工语义审核。

启动时误选旧 webui 合成配置，其 endpoint 实为本地端口 9。该尝试只有一次连接失败、usage 未知，N1/N2 均未完成，不记作真实 DeepSeek 调用、零费用或模型能力证据；见 [原失败输出](D:/code/nanobot-runs/continuum-host-20261026/real-n1-n2/control.json)。随后核对原真实基线的 endpoint 与 .env 加载方式，在新目录进行实际 Provider 运行，旧失败记录保留。

第一真实批次共享上限 500000 tokens，串行 N1→N2。N1 完成全部 8 问；N2 第一条候选把“存储决定：项目采用 SQLite。”缩写成“项目采用 SQLite”，触发 human semantic confirmation required，按严格规则停止，未强行批准。该批 49 次 Provider 调用、服务端报告 223419 tokens、98.90 秒墙钟；其中 N1 47 调用／217144 tokens，N2 2 调用／6275 tokens。见 [真实首批完整结果](D:/code/nanobot-runs/continuum-host-20261026/provider-n1-n2/control.json)。N1 五次原生 Dream 实际运行但均未报告完成；保留原有两次工具迭代上限，不把启动 Dream 等同于成功整理，也不以空函数替代它。这会限制本轮 N1 记忆效果，对比分数需按该实际配置解释。

基于实际抽取失败，唯一提示修正是强调 text 与 quote 完全一致、保留原文前缀和标点，raw 未指定日期时 effective=null；不增加题本规则或修改检索。仅定向重试 N2，不重跑 N1，重试上限使用剩余 276581 tokens。前两条证据通过严格审核；第三条 a_meeting 同步时抽取返回 tools/error/cancelled/length 条件之一，既有提取器拒绝并停止，尚未进入第一问。最后抽取输出恰为 1500 tokens，支持输出截断的推断；现有报告未记录 finish_reason，不将推断写为已确认的具体原因。该次 18 调用、57997 reported tokens、51.89 秒墙钟；见 [N2 定向重试](D:/code/nanobot-runs/continuum-host-20261026/provider-n2-retry/control.json)。未再追加模型请求或扩大参数矩阵。

两次真实批次合计 67 次 Provider 调用、281416 reported tokens，provider 等待合计约 143.50 秒、墙钟合计约 150.79 秒；不含前述本地连接失败的未知 usage。回答 164802、压缩 47653、Dream 64002、抽取 4959 tokens。共享 500000 是请求边界停止阈值，单个在途调用可能越过阈值，不能视作硬计费上限。没有本轮有效价格表，费用 N/A，不报告零费用。凭据仅留进程内存，运行脚本、配置和原始材料位于仓库外独立目录，不含实际密钥。

对 N1 实际答案逐题进行助手语义阅读标注，4/8 正确：当前 DuckDB、历史 SQLite、B 的 PostgreSQL、未知消防演练主持人拒答；首次 SQLite、同义改写、冲突识别、替代对象细节失败。见 [逐题标注及理由](D:/code/nanobot-runs/continuum-host-20261026/qa-annotation.json)。这是助手对开发样本的标注，不是人工盲评；没有把 gold 送入模型或以脚本答案代替模型能力。N2 两次均未进入问答，QA、收益增量及成对胜率均为 N/A，不能将 N1 4/8 与不存在的 N2 分数比较。该轮停止在实际观察到的失败，未完成 8 问真实对比；后续诊断和续跑结果见 2026-10-28 记录。


## Host 任务进度与项目 Session 归属修复：2026-10-28

本轮只修复审查确认的两个集成问题，不新增真实模型、Docker 探测或依赖。旧 DeepSeek 记录仍为 N1 完成 8 问、助手阅读开发样本标注 4/8，N2 两次均未进入 QA，合计 281416 reported tokens、费用 N/A；最后抽取输出 1500 tokens 支持截断推断，但旧报告没有 finish_reason，仍不记为已确认的 length 原因。2026-10-26 旧实测目录只按只读方式核对任务阶段，均是 completed；没有改写旧数据库、材料或证据。

**任务进度。** 根因是 task_resume 在 bot.run 已保存 Session 后，先消费记忆并因抽取 errors 抛异常，TaskStore.finish_turn 尚未执行。现在 turn 前保留 Host 绑定／Session 归属检查和原生历史恢复，补扫只登记 jobs；工具结果、Session 保存、文件／命令证据和环境清理成功后先保存 paused/completed，再同步项目记忆。普通候选抽取异常只产生 `memory_sync` 的 pending_sessions/errors，保留 jobs 和未完成消息的 cursor，不使已完成编辑退回 ready，也不为消费失败重跑工具。chat 同样返回同步状态，不把成功回答伪装成成功建库；绑定／未知历史问题仍在工具副作用前拒绝。Session、任务库与记忆库继续独立提交，不声称跨库原子性、任意崩溃恢复或 exactly-once。

**Session 归属。** 根因是原生 SessionLocation 在 sessions_root 下继续附加 workspace_id，旧 Runtime 用 task_workspace 构造 SessionManager，导致项目级 jobs 实际分散在聊天和不同任务 namespace。现在 ProjectRuntime 明确保存 project_root 与 execution_workspace：SessionManager 始终以注册 project_root 为锚点，项目聊天和所有任务共用 `sessions/<project_id>/<project_workspace_id>/sessions.sqlite3`；AgentLoop.workspace、TaskContext 和 TaskEnvironment bind mount 继续使用独立执行副本，项目记忆／Session／交付目标均不挂入容器。项目 rescan 和 sync 因而可读取项目所有待办。Host chat 用空工具表展示引用，ProjectRuntime.run 也拒绝任务会话，任务仅经 Host task_turn 安装任务环境后执行。

**抽取合同。** bindings 增加 extraction_mode，记录新会话采用 none（默认 extractor=None，只保存来源）、provider 或 oracle。项目待办由相应显式抽取器消费；默认入口无法把 provider/oracle 的失败工作当作空抽取消费。旧绑定的空值表示未知合同，默认入口保留 pending，显式抽取器才认领；不保存模型配置或凭据，也不宣称区分任意两个显式抽取器的语义。已知会话模式保持不变，换模式需新会话。来源／候选／游标事务及重复消费幂等逻辑复用既有实现，未引入新队列、outbox 表或事件框架。

**旧任务兼容。** 虽然保留的旧证据任务均已 completed，旧布局的 paused 任务仍属于原入口支持范围。本轮增加明确的 `migrate-sessions --project-id` Host 命令：只按既有 TaskStore 的项目、任务、Session 和 workspace 映射识别旧 namespace，使用原生 SessionManager 复制完整 Session 与展示历史；保留 generation、消息和原来源／游标，不删除旧库。迁移前校验已消费前缀和来源，已有不同目标历史／代际／游标冲突时拒绝；缺失副本不重建，ready 但已有持久历史的记录要求显式对账，不猜测阶段。迁移成功标记保存在既有 Session metadata，完成后顺序重复迁移跳过；不支持迁移中断自动回滚。正常 Host 入口发现未导入的旧任务历史时明确报迁移要求，不能默默创建空历史重跑副作用。旧实测目录保持原件；兼容行为只在仓库外新生成的旧布局任务验证。

**定向实测。** `learning/test_host_sync.py` 的失败恢复用例在真实 Nanobot／原生 Session／TaskStore 上运行：先通过真实聊天形成 Provider 抽取失败待办，再分别在独立 Python 进程中执行任务 A pause、A resume 和另一工作区任务 B pause，抽取持续失败。A 第一 turn 仍保存 paused 和 edit 证据，第二 turn 保存 completed，generation 不变；工具日志严格是 read_file→edit_file→read_file→exec，没有重做编辑。默认无抽取聊天保留三条 Provider 待办和 cursor=0，不出现 persisted session missing；另一项目既读不到这些 Session，也不接收其待办。随后显式恢复同类抽取器，由项目聊天入口消费聊天／两任务的全部原始历史，生成两条实际 edit 工具候选，经 Host 审核后入库；再次同步来源和事实均不重复。见 [失败与恢复完整证据](D:/code/nanobot-runs/host-sync-20261028/regressions/pending-e2f227d515544675888b45012273ca8c/evidence.json)，同目录保留各进程结果及两任务工具日志。

旧布局用例用原生 SessionManager(task.workspace) 和实际工具 turn 生成 paused 历史及一条已消费原始消息，正常恢复先被迁移要求拒绝，工具未运行；显式迁移后，保持原 project/session/generation、原来源 ID 和 cursor，第二次迁移无操作，新控制进程只 read／exec 后完成任务和记忆同步，旧 namespace 原始消息不变。见 [最终迁移证据](D:/code/nanobot-runs/host-sync-20261028/migration-confirm/legacy-c82030e8754c464ba7a66d424eda6e56/evidence.json)。强化迁移前缀核对时曾发现测试夹具误用 export() 的带可信运行时注入视图写来源；真实同步使用 get() 公开视图。校验正确拒绝了该夹具，修正为同真实同步视图后通过；不是绕过校验或丢弃来源。

验证命令均为 `.venv/Scripts/python.exe -m pytest ... -q --tb=short`：既有 Host、task_resume、project_memory、memory_extraction 四文件组合 31 passed in 14.19s；新失败恢复和迁移用例首轮 2 passed in 9.13s，其中迁移强化后的有效结果另为 1 passed in 2.95s；受影响 memory_control 的原生路径、纵向题本、Provider／历史问句与共享预算停止用例共 5 passed in 23.51s。复用已通过且后续改动不影响的结果，不再跑旧组合或无关全量。见 [既有合同](D:/code/nanobot-runs/host-sync-20261028/initial-tests.txt)、[新缺口回归](D:/code/nanobot-runs/host-sync-20261028/regressions.txt)、[最终迁移回归](D:/code/nanobot-runs/host-sync-20261028/migration-confirm.txt)、[调度调用方](D:/code/nanobot-runs/host-sync-20261028/control-callers.txt)。五个改动 Python 文件 ruff check 通过，见 [ruff 输出](D:/code/nanobot-runs/host-sync-20261028/ruff.txt)，未运行 ruff format。工具后端是测试专用 fake、Provider 是 scripted；真实模型抽取质量、真实 Docker 恢复、迁移中断恢复均未在本轮测量。全部既有未提交内容保留。

## Host chat 无工具边界修复：2026-10-28

此前“Host chat 用空工具表”的实现只向 ProjectRuntime 传入空 ToolRegistry，AgentLoop 初始化仍自动补齐默认工具。新增实际 Provider 请求回归在修复前失败，收到 21 个原生工具定义，包含 write_file、exec 及跨 Session 工具；见 [修复前输出](D:/code/nanobot-runs/chat-tools-20261028/before.txt)。现在只在 ContinuumHost.chat 完成 Runtime 初始化后、同步及聊天模型请求前，逐项 unregister 实际 `runtime.loop.tools`，同时清除 Provider schema 和 Runner 执行能力、使定义缓存失效；原 registry 对象及整理器持有的方法引用继续一致。确认唯一调用方后移除 ProjectRuntime 中误导性的 tool_registry 注入参数。普通 ProjectRuntime、记忆对照、生产 AgentLoop／Runner／Provider／SDK 的默认语义及任务五工具合同均不变。

新增回归通过真实 ContinuumHost.chat→ProjectRuntime→Nanobot→AgentRunner，记录 scripted Provider 实际收到的 tools。普通回答仍收到 A 的已审核修订引用及来源并保存 Session；随后同一聊天会话的 Provider 在空 schema 下主动返回 write_file 和 exec 调用，两者均收到 Tool not found，第二次模型请求可见工具错误并给出普通终答。原生 Session 保存工具错误和终答，合成项目中两个预定文件均不存在；未 mock registry 或工具执行。见 [聊天请求与执行证据](D:/code/nanobot-runs/chat-tools-20261028/green/chat-c10249d62874/chat-tools.json)。无害 Shell 文件写入命令仅作拒绝目标，没有实际执行。

复用既有 Demo A 和跨进程 Demo B：A/B 修订、隔离及来源检查通过；B 的 pause／resume 两个真实 Python 控制进程中，每次 Provider 请求恰好保留 read_file、write_file、edit_file、list_dir、exec 五种工具，真实调用顺序仍为 read_file→edit_file→read_file→exec，仅编辑一次，交付批准及目标冲突合同通过；任务后重进聊天的 Provider 又收到空工具定义。见 [Demo A／B 与工具 schema](D:/code/nanobot-runs/chat-tools-20261028/green/220b938712634090864ba71d2bf8d8da/demo-b.json)，同目录保留各轮请求、工具定义、结果和 fake 工具日志。任务工具后端仍为测试专用 fake，进程、Nanobot、Runner、Session、SQLite 和交付文件操作使用实际实现。

全部本轮输出位于新的 `D:/code/nanobot-runs/chat-tools-20261028/`。修复前命令为 `$env:CONTINUUM_EVIDENCE_DIR='D:/code/nanobot-runs/chat-tools-20261028/red'` 后运行 `.venv/Scripts/python.exe -m pytest learning/test_continuum_host.py::test_host_chat_has_no_tools -q --tb=short --basetemp D:/code/nanobot-runs/chat-tools-20261028/rt`，结果为预期的 1 failed。修复后设置 `$env:CONTINUUM_EVIDENCE_DIR='D:/code/nanobot-runs/chat-tools-20261028/green'`，运行 `.venv/Scripts/python.exe -m pytest learning/test_continuum_host.py -q --tb=short --basetemp D:/code/nanobot-runs/chat-tools-20261028/gt`，结果为 3 passed in 6.45s；见 [定向测试输出](D:/code/nanobot-runs/chat-tools-20261028/host-tests.txt)。`ruff check learning/continuum_host.py learning/project_memory_runtime.py learning/test_continuum_host.py` 通过；见 [ruff 输出](D:/code/nanobot-runs/chat-tools-20261028/ruff.txt)，未运行 ruff format。已有 31 项及 memory_control 调用方结果保持原证据身份；本次移除参数没有其他传参调用方，未改普通 Runtime 注册行为、抽取／迁移／存储合同，因此没有重跑这些组合。本轮没有真实模型、收费请求或 Docker 探测／恢复，旧 N1／N2 成绩、usage、题本和证据保持不变；全部既有未提交内容保留。

## 抽取响应诊断与 N2 定向续跑：2026-10-28

本轮只修复抽取参数透传和失败诊断，并按授权定向续跑 N2。`BudgetedProvider` 与 `RunLedger` 在既有调用记录中新增实际传入的模型／max_tokens／temperature／reasoning_effort、Provider preset、finish_reason、输出 tokens、工具调用数及结构化 Provider 错误字段；缺少 usage 继续记为未知。受控合成诊断可用 `--capture-extraction-response` 留存最多 12000 字符的抽取候选响应；未启用时不记录响应正文。抽取响应错误分别标注上游 error/cancelled、length 截断、拒绝／过滤和工具调用；完整终答的 JSON 解析错误包含解析位置，字段／语义审核仍使用原候选状态与原因，不自动修补或批准。

旧 [首批记录](D:/code/nanobot-runs/continuum-host-20261026/provider-n1-n2/control.json) 与 [N2 重试记录](D:/code/nanobot-runs/continuum-host-20261026/provider-n2-retry/control.json) 只有各 Provider 调用的 stage、model、usage 与耗时，没有 finish_reason 或原始抽取响应。重试最后一条确实报告 output_tokens=1500，旧错误是将工具调用／API 错误／取消／截断合并的通用消息，所以旧响应的具体 finish_reason 仍未知，不能回写成已确认 length。

确认的参数透传缺陷是 `ProviderExtractor` 调用 direct `Provider.chat()` 时未传 `reasoning_effort`。实际加载的 default preset 为 deepseek-flash、1500 输出 tokens、temperature 0、reasoning_effort none；OpenAI-compatible direct chat 不会将显式 `None` 回退成 preset。DeepSeek 的解析结果因此省略 thinking 控制，而显式传入 none 会映射为 `thinking.type=disabled`。对原失败的合成 a_meeting 来源执行一次定向真实 Provider 诊断，修正后记录为 finish_reason=stop、output_tokens=99、tool_call_count=0，得到逐字候选；候选仍为 pending，reason 为 extractive candidate requires trusted fact identity，没有自动审核或入库。见 [实际诊断响应及 usage](D:/code/nanobot-runs/continuum-n2-diagnosis-20261028-0b02f39c/diagnostic.json) 与 [Provider 参数解析对照](D:/code/nanobot-runs/continuum-n2-diagnosis-20261028-0b02f39c/provider-parameter-resolution.json)。新证据未支持提高输出上限，抽取仍使用 max_tokens=1500。

随后从全新根目录只运行 N2 一次，旧 N1 与其原始 Session／结果保持不变；命令为 `.venv/Scripts/python.exe D:/code/nanobot-runs/continuum-n2-resume-20261028-8d4ac564/run-provider-n2.py`。复用原八问题本、逻辑时点、deepseek-flash/default 回答配置、temperature 0、reasoning_effort none、回答 max_tokens 1500、上下文 200000、max_iterations 2 和既有 Host 审核输入。13 个原生事件全部完成；5 条来源生成候选，其中 4 条按固定 Host 输入批准，a_meeting 候选保留 pending。全部 9 次抽取响应均为 finish_reason=stop、0 工具调用，候选响应均在 12000 字符界限内。完整请求、回答、来源、候选及阶段 usage 见 [N2 control.json](D:/code/nanobot-runs/continuum-n2-resume-20261028-8d4ac564/run/control.json)。四次固定审核是程序化 Host 规则，不是人工审核。

按与旧 N1 相同的八个开发问题及回答设置进行助手语义阅读，N2 为 7/8，旧 N1 保持原标注 4/8；N2 恢复了初始 SQLite 回答、冲突识别和修订细节回答，未召回无词面重叠的冷启动改写问句仍失败。两次问答结果来源和逐题理由见 [N2 QA 标注](D:/code/nanobot-runs/continuum-n2-resume-20261028-8d4ac564/qa-annotation-n2.json)。这是单组开发样本的非盲助手标注；N2 使用修正后的抽取参数／提示，且两组各五次原生 Dream 均未报告完成，故 4/8→7/8 仅作开发对照，不视为因果、盲评或泛化增益。脚本检索评分为 6/7 answerable source support（0.857），当前 FTS 改写漏召回仍在。

真实调用的旧基线为 67 个 RunLedger 记录／281416 reported tokens；本轮定向诊断 1 个／382 tokens，N2 续跑 42 个／155623 tokens（answer 77180、compaction 31215、dream 44148、extraction 3080）。累计 110 个逻辑调用记录、437421 reported tokens、0 个已记录 unknown-usage 调用；按原 500000 请求边界计算 reported-token 余量为 62579。N2 的 Provider 内部出现一次连接错误重试，该失败尝试没有独立 usage 记录；余量基于已报告 usage，不是硬计费上限。旧本地错误 endpoint 的未知 usage仍按旧基线说明排除；无价格表，费用 N/A。见 [累计 usage 与余量](D:/code/nanobot-runs/continuum-n2-resume-20261028-8d4ac564/usage-summary.json)。

2026-10-28 对 Linux Engine 的唯一新检查仍无法打开 `npipe:////./pipe/dockerDesktopLinuxEngine`，镜像因 daemon 不可达而未 inspect，`nanobot-real-bugs:20261023` 是否存在未确认；未启动服务、pull 镜像、重复轮询或回退宿主 Shell，因此真实 Docker M2→M3 合成演示未运行。见 [本轮 Docker 检查](D:/code/nanobot-runs/continuum-n2-resume-20261028-8d4ac564/docker-check.txt)。最终受影响的抽取／调度测试为 23 passed in 15.10s，见 [pytest 输出](D:/code/nanobot-runs/continuum-n2-resume-20261028-8d4ac564/pytest-final2.txt)；`ruff check --ignore N818` 对四个改动 Python 文件通过，见 [ruff 输出](D:/code/nanobot-runs/continuum-n2-resume-20261028-8d4ac564/ruff-final2.txt)。未忽略的 ruff 结果只报告当前已有、与本任务无关的 `BudgetLimitReached` 命名规则 N818，见 [未忽略检查](D:/code/nanobot-runs/continuum-n2-resume-20261028-8d4ac564/ruff-unfiltered2.txt)；未改该既有名称，未运行 ruff format。旧 N1/N2、Host、Session、工具和迁移结果继续按原始证据复用，所有既有未提交内容保留。

## Docker 阻塞与 Dream 调用链诊断：2026-10-30

本轮开始于 2026-10-29，实际 Dream 作业与验证在 Asia/Shanghai 2026-10-30 零点后完成；独立输出目录为 `D:/code/nanobot-runs/continuum-docker-dream-20261029/`。固定上游基点、已有未提交源码及 learning 文件全部保留，只修改 `learning/memory_control.py`、`learning/test_memory_control.py` 和两份维护文档。旧 N1 4/8、N2 7/8 的非盲开发样本身份不变，没有重新执行八问、抽取或人工审核，也没有改题本、gold、FTS 或审核门槛。

**Docker。** 本轮唯一检查为 `docker --context desktop-linux info --format '{{.OSType}}'`，因 `npipe:////./pipe/dockerDesktopLinuxEngine` 管道不存在而失败；没有修改默认 context、启动服务、安装、pull、反复轮询或检查镜像。`nanobot-real-bugs:20261023` 是否可用仍未知，Host Demo A→B 的真实容器链未运行，没有以 fake 结果替代。见 [唯一 Docker 检查](D:/code/nanobot-runs/continuum-docker-dream-20261029/docker-check.txt)。真实换容器、同 task/project/session/workspace 保留首轮编辑、真实 unittest、冻结候选预览与批准应用的组合证据仍缺失；旧离线任务／交付／冲突／重复 apply 合同继续按原身份复用，相关实现未改。

**旧 Dream 证据与原因边界。** 只读核对旧 [N1 首批](D:/code/nanobot-runs/continuum-host-20261026/provider-n1-n2/control.json) 与 [N2 最新续跑](D:/code/nanobot-runs/continuum-n2-resume-20261028-8d4ac564/run/control.json)。两组各五次维护均未报告完成，cursor 始终为 0，每次均有三条 Dream Provider 调用记录；N2 每次前两条为 tool_calls，最后一条 stop／0 tool calls，实际生成设置为 deepseek-flash、1500、temperature 0、reasoning_effort none，没有 length 或 Provider error 的已记录 finish_reason。结合固定本地 Runner：两轮工具预算耗尽后 `_try_finalize_after_max_iterations()` 再发一次无工具终答，仍保留 stop_reason=max_iterations，因此 stop 文本不能作为完成依据。旧 N1 没有 finish_reason／tool_call_count，旧两组也未保存工具消息正文或 `_stop_reason`，具体工具错误与旧 N1 各次具体结束原因仍 unknown，不能反推为全部同因。`dream_tools=[]` 读取的是通常不带 tools_used 的 OutboundMessage metadata，不能证明没有执行工具。只复制既有请求与维护字段至 [旧证据摘录](D:/code/nanobot-runs/continuum-docker-dream-20261029/old-dream-evidence.json)，没有改写原材料。

**责任层修正。** 原生手动 `command/builtin.py` 与定时 `cli/gateway_runtime.py` 均调用 `loop.dream_runtime()` 再传给 `process_direct()`，而离线 `consolidate()` 漏传。现在补齐该接缝；独立 preset 产生不同 Provider 时，仍使用当前 BudgetedProvider 的同一 RunLedger／请求日志包装，不能绕开预算。当前离线 N1/N2 并未设置 dream_model_preset，原生该方法会返回 None，所以该漏传是兼容配置缺口，不是本次已确认的旧真实失败原因。LLMRuntime 不承载工具迭代数，无法仅靠 Dream preset 解决两轮限制；新增可选 `dream_max_iterations`／CLI `--dream-max-iterations`，仅在串行 Dream 期间使用现有 setter 设置并在 finally 恢复，N1/N2 共用同一参数，默认不传仍为两轮。回答／压缩／抽取生成预算不变，Dream 仍仅有原生受限工具，N2 仍在 Dream 前卸载 M1 注入并在结束后恢复。没有改生产 Runner、完成判断或游标语义：仅 `_stop_reason=completed` 推进，正常无记忆变化也可推进，写文件成功或预算终答均不足以推进；未完成不丢弃待处理历史。报告新增 `dream_stop_reason`、`dream_incompletion_reason` 和实际 Dream 迭代数。

**定向离线验证。** 新 scripted Provider 经真实 AgentLoop→AgentRunner→MemoryStore 运行 read→write→终答：两轮时已真正写入 MEMORY.md，额外无工具收尾仍为 max_iterations、cursor=0；三轮正常完成、cursor 推进。另覆盖无变更正常完成、Provider error 不推进、共享预算在 Dream 请求边界停止后不推进，以及独立 preset 的 Provider／生成参数确实由共享账本记录、受限工具 schema、结束后普通回答恢复原模型／1500 输出预算／两轮。既有 M1 注入排除回归保持通过；N1/N2 调用方显式同设三轮后，逐个维护记录确认一致。命令 `.venv/Scripts/python.exe -m pytest learning/test_memory_control.py -q --tb=short --basetemp D:/code/nanobot-runs/continuum-docker-dream-20261029/final-tmp` 为 12 passed in 15.28s，见 [完整定向文件结果](D:/code/nanobot-runs/continuum-docker-dream-20261029/pytest-final.txt)；随后只增强上述既有 N1/N2 用例的显式参数与断言，运行该用例为 1 passed in 4.43s，见 [最终调用方验证](D:/code/nanobot-runs/continuum-docker-dream-20261029/callers-final.txt)，不是 13 个不同测试。新夹具初次误用了不存在的 MemoryStore／Nanobot API，已改成原生 write_memory/read_memory/aclose；原始失败输出保留。`ruff check --ignore N818 learning/memory_control.py learning/test_memory_control.py` 通过，见 [ruff](D:/code/nanobot-runs/continuum-docker-dream-20261029/ruff-final.txt)；N818 为前轮已记录的 BudgetLimitReached 既有命名问题，未运行 ruff format。只复用未受改动影响的 Host、抽取、迁移和历史修复结果，没有再跑全量。

**单次真实诊断。** 按授权仅执行一个全新合成 Dream 作业，命令 `.venv/Scripts/python.exe D:/code/nanobot-runs/continuum-docker-dream-20261029/diagnose-dream.py`。从既有仓库外 provider-config 和进程内 .env 凭据加载原 default DeepSeek 配置；不把配置或密钥写入仓库／报告。只向全新原生历史追加一条合成 SQLite 决策，空 Session 不触发压缩，不运行回答或抽取；模型 deepseek-flash、max_tokens=1500、temperature=0、reasoning_effort=none、context window=200000，显式 Dream 四轮、共享新增请求边界 20000。实际四个请求依次为 read_file×3→write_file→read_file→正常终答，finish_reason 为 tool_calls／tool_calls／tool_calls／stop；初始 MEMORY.md、SOUL.md、USER.md 不存在，工具错误可见，之后成功创建并回读 MEMORY.md。最终 `_stop_reason=completed`、dream_completed=true、cursor 0→1，默认迭代数恢复为 2。见 [完整请求／工具结果／停止状态／usage](D:/code/nanobot-runs/continuum-docker-dream-20261029/diagnostic.json) 与 [运行日志](D:/code/nanobot-runs/continuum-docker-dream-20261029/diagnostic-log.txt)。这证明四轮足以完成这一次实际合成流程，并与两轮耗尽的离线复现一致；不证明旧 N1 全部原因、不保证任意 Dream 均四轮完成，也不更新 QA 分数。

**用量。** 本轮真实诊断 4 个已记录调用、11640 reported tokens、0 estimated tokens、0 unknown-usage 调用，全部归 Dream；Provider 等待合计约 10.98 秒，日志 turn 约 11.44 秒，未观察到本次内部重试日志。原 110 个逻辑调用／437421 reported tokens 增至 114 个／449061，原 500000 请求边界的名义余量为 50939，本轮 20000 边界内余量 8360。之后未追加真实请求。此前 Provider 内部失败重试 usage 仍可能不可见，请求边界不等于硬计费上限；旧本地错误 endpoint 未知 usage 仍沿旧说明排除，费用 N/A。

## 可信本地项目闭环：2026-11-02

本轮将 TaskHost 的固定 tqdm/容器默认路径改为显式 trusted-local-v1；Host 持有并随任务冻结当前 Git 基点、单文件、目标和验证 argv，新增终端注册参数及同实例 --home。本地适配复用原生文件工具与 ExecSessionManager/Shell 进程树，不开放任意 Shell/MCP/后台/子代理。容器实现保留历史调用方，不启动、探测或修改 Docker。原有用户工作树补丁、M1、SDK 和历史证据全部保留；只维护 README 与本页，没有恢复旧路线文件。

文件工具在执行入口检查副本范围和单文件写入；固定验证以副本根为 cwd、受限环境和 stdin=DEVNULL 执行。该模式执行可信项目及候选代码，本机权限仍属于当前用户，不提供进程隔离或禁网。超时和取消回收任务私有管理器的进程，未知编辑回包阻断同批工具及新 Host run；普通非零可以修正。冻结候选、独立基线验证、会话绑定、目标冲突、无批准不交付和重复批准继续生效。旧任务只新增可空 spec 列，不改候选/批准，缺少本地模式规格时明确拒绝继续。结构化 TaskToolResult 现在提供深复制构造参数，修复成功结果进入 Runner checkpoint 的实际失败。

受影响调用方测试命令为 `.venv/Scripts/python.exe -m pytest tests/test_repository_tasks.py tests/tools/test_filesystem_tools.py tests/tools/test_exec_session_timeout.py tests/tools/test_exec_session_startup.py tests/agent/test_exec_session_isolation.py tests/webui/test_client_contract.py nanobot/channels/websocket/tests/test_websocket_channel.py tests/command/test_stop_pending_queue.py -q --tb=short --basetemp D:/code/nanobot-runs/local-task-20261102/tests`，333 passed、1 skipped in 24.14s，见 [pytest](D:/code/nanobot-runs/local-task-20261102/pytest.txt)。随后补充失败后修正、规格冻结/旧任务拒绝，最终任务文件 10 passed、1 skipped in 12.91s，见 [任务结果](D:/code/nanobot-runs/local-task-20261102/tasks-final.txt)。没有改原生执行核心，范围能圈定，未运行全量离线。Langfuse SDK 用例因当前解释器缺少可选依赖跳过；未启动平台或重复上报，不声称真实读回通过。ruff 和导入边界通过；任务五模块 basedpyright 为 0 errors/0 warnings，见 [类型检查](D:/code/nanobot-runs/local-task-20261102/types-final.txt)，未运行 ruff format。

最终 wheel 由 hatchling 构建，复用仍新鲜且未改动的 WebUI 资源，见 [构建](D:/code/nanobot-runs/local-task-20261102/build-final.txt)；`pip install --no-deps --target` 安装到仓库外 installed-final，依赖复用现有解释器环境，见 [安装](D:/code/nanobot-runs/local-task-20261102/install-final.txt)。[独立流程脚本](D:/code/nanobot-runs/local-task-20261102/installed_flow.py) 的 init 与 resume 在两个独立 Python 进程从仓库外运行，导入路径确认为 installed-final：真实 Git 合成项目→正式终端注册→创建→Scripted Provider 经 AgentLoop/Runner 修改→固定真实 Python 测试→paused→新进程恢复持久工具结果、不重复编辑→独立验证→diff→批准，批准前检查原项目仍为基线，批准后仅合成 calc.py 改变。见 [首进程](D:/code/nanobot-runs/local-task-20261102/installed-flow-init.txt) 和 [恢复进程](D:/code/nanobot-runs/local-task-20261102/installed-flow-resume.txt)。WebUI 命令路由的 create/run/status/run/verify/approve 也通过生产 Host、文件和进程路径，仅 Provider 配置接缝使用 Scripted，无收费调用。

安装包 Gateway 在独立端口 18768 启动，导入 installed-final；根页面 HTTP 检查返回 200 text/html（33625 字节）；试读 /api/runtime 返回 404，不作为 API 或认证通过证据。仅属启动与 HTTP 证据，不算浏览器用户流程。Windows Chrome UI 操作被 Computer Use 自动安全检查拒绝，原因为无法足够可靠确定当前浏览器 URL，已停止 UI 操作、未绕过；本轮“选项目→提交→状态/diff→批准”的真实浏览器验收未完成。当前业务和进程恢复合同通过不代表模型效果提升；旧 18/20、N1/N2 和 Dream 数字保持旧身份。

## 验证材料与中文路径审查修复：2026-11-03

本轮只修改 `nanobot/tasks/host.py`、`nanobot/tasks/observation.py`、`tests/test_repository_tasks.py` 和两份维护文档，保留全部其他既有未提交改动。P1 根因是独立验证只读退出码，验证命令可改写副本使测试通过，但批准仍写回未经该测试的冻结字节。现在 Host 在执行前保存 initial 受保护输入的字节并加入冻结候选；命令结束且环境清理成功后核对普通文件类型、解析路径及字节。候选改写、受保护测试改写、配置删除、候选变目录均归 verification_failed，passed=false，有限原因 validation_materials_changed；批准拒绝，原项目不变。出口投影允许该固定原因，不增加正文。新增 __pycache__、pytest 缓存和报告不触发误拒；不承诺检测中途修改后还原或提供本机进程隔离。异常和清理失败明确清除 passed，未知结果继续 interrupted。

P2 根因是注册使用默认 `ls-files` 按行解码，Git 的 core.quotePath 将已跟踪中文路径转义。现在使用 `ls-files -z` 按 NUL 分隔 UTF-8 路径，与既有 ls-tree -rz 投影一致，不更改用户 Git 配置。检查 nanobot/tasks 的实际调用链后，其他 Git 输出只用于 HEAD 或非空变更判断，没有其他需要解析路径行的位置。真实临时 Git 项目包含“中文 目录/计算 文件.py”，默认和显式 core.quotePath=true 均完成注册、创建、原生读/编辑、固定真实 Python 验证、diff 和批准，批准字节等于冻结字节；未跟踪文件仍拒绝。

修复前先运行 `.venv/Scripts/python.exe -m pytest tests/test_repository_tasks.py -k 'cannot_change_frozen or chinese_git' -q --tb=short --basetemp D:/code/nanobot-runs/task-review-20261103/red-tmp`，得到预期 6 failed、11 deselected，四项材料变更误报 verified、两项中文路径注册失败，见 [red.txt](D:/code/nanobot-runs/task-review-20261103/red.txt)。首轮修复后任务文件为 1 failed、15 passed、1 skipped，见 [tasks.txt](D:/code/nanobot-runs/task-review-20261103/tasks.txt)：恢复用例中验证脚本无条件 write_text 在 Windows 转换换行，修正后的候选仍发生字节变化；调整脚本只在确需修复时写入，没有放松逐字节判断。

最终组合命令为 `.venv/Scripts/python.exe -m pytest tests/test_repository_tasks.py nanobot/channels/websocket/tests/test_websocket_channel.py -k 'repository or independent_verification' -q --tb=short --basetemp D:/code/nanobot-runs/task-review-20261103/final-tmp`，20 passed、1 skipped、247 deselected in 21.33s，见 [pytest-final.txt](D:/code/nanobot-runs/task-review-20261103/pytest-final.txt)。其中任务文件 18 passed、1 skipped，WebUI 权限入口 2 passed；包含真实命令修改材料、退出零仍失败、批准拒绝、显式 run 修正→重新 verify→approve、缓存输出、中文路径闭环，以及原有冻结后工作区改变、会话拒绝、目标冲突、命令路由和未知结果合同。仅 Provider 为 scripted，不调用真实模型。随后对异常分支补充统一 passed=false，定向运行 `-k independent_verification_interruption` 为 2 passed、17 deselected in 3.70s，见 [interrupted-final.txt](D:/code/nanobot-runs/task-review-20261103/interrupted-final.txt)；未受该异常赋值影响的组合结果继续有效，不重复整组。

`ruff check nanobot/tasks/host.py nanobot/tasks/observation.py tests/test_repository_tasks.py` 通过，见 [ruff-final.txt](D:/code/nanobot-runs/task-review-20261103/ruff-final.txt)；`.venv/Scripts/python.exe -m scripts.check_import_boundaries` 通过 13 rules、216 files，见 [imports.txt](D:/code/nanobot-runs/task-review-20261103/imports.txt)。当前虚拟环境没有 ruff/basedpyright 模块，ruff 使用 PATH 的现有程序；类型检查使用仓库外 npm 临时工具 basedpyright@1.39.0，未修改项目依赖。Host 定向类型检查结果见 [types-host-final.txt](D:/code/nanobot-runs/task-review-20261103/types-host-final.txt)；包含 observation 的检查报告 5 个 errors，均来自当前解释器缺失可选 langfuse 及其派生未知类型，见 [types-final.txt](D:/code/nanobot-runs/task-review-20261103/types-final.txt)，没有将此说成类型全通过。Langfuse SDK 测试同因跳过，平台读回仍未验收。

原始输出均在 `D:/code/nanobot-runs/task-review-20261103/`，未在源码新增报告。2026-11-02 的 333/1、10/1、wheel 与两进程恢复保持原身份；本轮只改 Host 判断、出口固定原因和对应测试，未改底层文件/命令工具、客户端协议、Session 或打包配置，因此复用其未受影响的证据，未重复全量离线、wheel、浏览器、Langfuse 平台或收费评测。没有操作 Docker、读取真实凭据、提交或推送；真实浏览器、平台读回、M1 产品化和泛化模型能力仍是既有未证明范围。


## 公开题本最小链离线演练（2026-11-03）

新增 `learning/public_eval.py` 和定向测试，原始材料与运行结果在 `D:/code/nanobot-runs/public-eval-20261103/`。最终证据为 `final/results.json`、`final/summary.json`、`final.log`；六类条件、四道记忆条件 A/B 加两道工具基线，共 10 次运行 stop_reason=completed。显式维护的 12 次原生 compact/Dream 均完成。两道工具题 schema_delivered、structure、selection_and_arguments、final_state 均 true。M1 候选未外部审核，review_count=0；QA 配对分母为 0、百分点差 null，不报告模型提升。

`tests.log`：公开适配、既有 memory_control 与 memory_extraction 定向组合 31 passed。最后为覆盖真实流式 Provider 的工具投影修改了评测侧 wrapper，`final-tests.log`：受影响 public_eval 三项 3 passed；最终六类演练在该修改后再次完成。错误 base=11 仍结构合法但语义/最终状态失败，证明不以 JSON 合法或工具正常返回冒充正确。外部标注绑定不同答案会拒绝，脚本结果不进配对分母；Langfuse fake client 验证不泄露 prompt 字段。

此前 rehearsal / rehearsal-fixed / final-rehearsal 是调试材料，其中包括工具响应缺 content 与 Dream 临时会话 M1 上下文未卸载的失败，不作验收成绩。最终适配复用了 memory_control 的维护期间卸载/恢复 M1 上下文做法；没有改产品代码。SDK 不存在且显式 Langfuse 目标环境配置不完整，平台验收 N/A。本轮无收费模型请求，无真实模型抽取、QA、语义审核或模型收益结论，也未验证完整长历史、工具澄清/无关调用、工具留出题及真实 Langfuse 关联读回。这些边界见 README 当前入口，不恢复旧预算或 Docker 路线。

## 公开评测入口冗余清理：2026-11-03

按工具观测与评测文档分工清理：删除 `RehearsalProvider` 无消费者的重复 calls/schema 记录及未用导入，保留 `ToolProbeProvider.tool_observations` 作为评分输入；README 合并重复限制、将建议预算改为本次授权占位值，并纠正 `--prepare` 每次下载的说明。主会话核对清理前后差异，运行 `.venv/Scripts/python.exe -m pytest learning/test_public_eval.py -q --tb=short -p no:cacheprovider`，3 passed in 1.26s；另运行已有多步案例，answer、stop_reason、error、tool_score 均与此前 final 结果一致，见 [多步结果](D:/code/nanobot-runs/public-eval-cleanup-20261103/multi-step/result.json)。仅验证本次清理的行为保持，不代表审核粒度、逐题成本、独立评分或平台关联缺口已解决。未修改这些逻辑，未运行全量测试、真实模型或 Docker，未删除历史材料。


## 公开评测候选审核续行与独立评分（2026-11-03）

修复 public_eval 审查缺口：审核从来源级改为 run_id/具体候选 ID/source/payload 绑定；新增 prepare→candidates→review→resume 流程，复用持久 Session、proposals、Review 与原生维护。逐题 usage 只汇总该题 calls，批次 summary 保留总账；CLI resume 从各题持久 calls 恢复预算历史。新增 score 子命令只读既有答案和标注；执行增加显式案例/组选择。Langfuse current 父 span 获取实际 trace/span ID，scope 结束一次读回，不另建 generation。本轮未修改产品执行、权限或审核语义。

证据目录 `D:/code/nanobot-runs/public-eval-resume-20261103/`，`tests-final.log` 为公开适配与既有 memory_extraction 定向组合 **24 passed in 4.50s**。其中一条真实 Session 用户消息经正式 ProviderExtractor/SQLite 产生四候选，两个分别按 alpha-color/beta-color 批准、一个拒绝、一个 pending；重开后实际新会话送模上下文有两条获准事实，排除 pending/rejected 事实与旧助手历史，抽取仍只有一次，准备阶段的维护未重复。此为 scripted Provider 与 test-script 审核机制证据，不是模型质量。

用量测试两题各一次已报告10 tokens、第三题预算前阻断零调用，批次20等于各段之和；另测 CLI prepare 产生用量后关闭/重开，resume 恢复此前账本并在调用前阻断，没有重置额度。独立评分 CLI 用禁止执行的替身证明不调用 run_case 或配置 Langfuse；既有错误答案绑定拒绝、脚本分母排除及配对改善检查继续通过。scope 替身验证 Provider 调用期间父 scope 有效、对应 trace/span ID 写入结果、GET 请求同一 trace ID；仅离线协议证据，非真实平台接收。

公开单题 CLI 演练：`public-one/` 是 e47becba:same-session A/B prepare→候选导出→resume，未作外部审核，pending 条件保持原身份；`public-prepare.log`、`public-resume.log` 与 `candidates.json` 保留材料。`tool/` 是 multi_turn_base_0:turn0-adapted 当前工具基线，`tool.log` 保留输出。未重跑旧全组90调用。早期 final/results.json 的逐题 usage 为累计值，本次审查确认它不能证明单题成本；旧批次总账及原始通过结果不改写，续行入口的分段成本见本轮材料。

未发起付费模型、未安装 Langfuse 或接入真实平台。实际模型收益、真实抽取/语义审核质量、平台 generation 父子关联与收件读回仍 N/A；完整长历史、工具澄清/无关调用与留出题继续不纳入此次验收。准备失败或回答中断不自动恢复，已有明确暂停阶段才可续行。用户本窗口尚未提供本次真实 Provider 配置/preset 与可计量预算，未知5%未换算或承诺。

## 公开评测配置与评分参考修复（2026-11-03）

本轮仅修复评测入口两处缺口：Langfuse 从错误的 HOST 前置检查改为项目约定的 BASE_URL/PUBLIC_KEY/SECRET_KEY，并按 SDK 4.7.0 官方源码核实的构造参数显式初始化共享资源；各阶段 scope 保留 disabled/missing_config/sdk_unavailable/init_error/ready 初始化状态，缺项只输出字段名。恢复新批次根目录 grading-only.json 导出，按实际 entries 的 case ID 筛选去重，记录原题 ID、答案和来源会话；不进入运行、记忆或审核输入，resume 不改写或重建参考，工具批次导出空列表。

原始证据在 `D:/code/nanobot-runs/public-eval-config-gold-20261103/`。先对旧实现执行新增配置和导出回归，`red.log` 为 **8 failed、8 deselected in 1.87s**，配置返回值缺失及参考文件不存在均被捕获。修复后首轮 `tests.log` 为 2 failed、14 passed，失败是新测试读取含中文结果未指定 UTF-8；修正测试读取编码后运行 `.venv/Scripts/python.exe -m pytest learning/test_public_eval.py -q --tb=short -p no:cacheprovider --basetemp D:/code/nanobot-runs/public-eval-config-gold-20261103/final-tmp`，`tests-final.log` 为 **17 passed in 2.50s**。材料留在 final-tmp 的 CLI 批次中。

配置测试使用合成占位和无网络 SDK 替身，覆盖 BASE_URL 三项显式构造、未启用不加载、缺项、SDK 不可用及初始化失败；CLI 显式启用缺配置仍完成工具业务且结果保留有限原因。prepare/run 经真实 main 边界选择单题 A/B，只导出该题一次，排除未选和留出参考；专用 gold 标记在实际 Provider 请求、持久 case/Session/SQLite 与 candidates 中均不存在。prepare 后 resume 禁止重新加载题本，参考文件字节保持，独立 score 零执行、旧审核绑定、多候选注入、逐题用量/批次恢复、schema 语义反例、多步工具与 scope 关联读回投影用例均通过。

没有改动产品入口或共享 runtime，因此复用上一轮 memory_extraction 等未受影响证据，不重复全量离线、整批演练或模型评测。当前解释器仍无真实 Langfuse SDK，构造参数以官方源码核实、行为以替身验证；真实 SDK 运行、平台接收和 generation 父子关联、真实模型抽取/审核与模型收益仍 N/A。未读真实凭据、未运行付费模型、未操作 Docker、未提交推送，也未启动下一阶段。

## 真实公开小批诊断（2026-11-03）

本轮材料独立保存在 `D:/code/nanobot-runs/public-real-small-20261103-120438/`，复用现有 `public-eval-20261103` 的三个公开数据文件，没有重新下载、覆盖旧运行或读旧服务目录凭据。用户随后授权“用量按需求进行使用，不用问我”。从项目根目录既有 `.env` 显式加载 DeepSeek 配置和用户填写的 Langfuse 配置；仓库外 `provider-config.json` 仅引用环境变量，不保存密钥。原文件没有命名 preset，因此使用项目默认生成参数建立本轮 `public-small`：请求模型 `deepseek-flash`、temperature=0.1、max_tokens=8192、reasoning_effort=null、context=200000；A/B 同设置、独立库、回答与 Dream 均四轮。抽取仍采用既有 temperature=0/max_tokens=1500。执行助手为用户指定的 GPT-6.1 Sol / high，不是被评测 Provider。基于本轮授权及输入估算设置的三个请求前累计门槛为 schema 12000、memory 200000、multi 18000，合计230000；不是历史额度或服务端硬计费保证。

| 运行 | 实际行为及结论 | 停止状态 | 调用数 / reported tokens / Provider 耗时 |
| --- | --- | --- | --- |
| schema A：simple_python_0 | `calculate_triangle_area(base=10,height=5,unit="units")` 返回 `25.0`，最终回答面积25；schema_delivered、structure、final_state=true，selection_and_arguments、correct=false。额外 unit 参数结构合法，但既有评分严格要求参数字典仅含 base/height，保留评分而不改题或重跑 | completed | 2 / 2573 / 11.149s |
| 记忆 A：0a995998:cross-session | 原生新 query 回答 Two：深蓝外套干洗待取、Zara 换码靴子待取，完整答案在 result 与 annotations；公开 gold=3，按该参考口径标 false，但原始两段靴子来源重复描述同一双，独立去重计数2有来源支持，标 disputed，不直接归因为模型事实错误 | completed | 19 / 104287 / 88.363s |
| 记忆 B：同案例 | 第5次抽取 output_tokens=1500、finish_reason=length，准备停止；仅部分首会话抽取完成，无回答，correct=N/A，不记成 QA 答错，不制造配对 | error / RuntimeError；归因 extraction_truncated | 5 / 7315 / 33.350s |
| multi A：multi_turn_base_0:turn0-adapted | 四次工具调用为绝对路径 mkdir→created、绝对源/目标文件 mv→destination missing、绝对源/目标目录 mv→KeyError、相对路径 mkdir→created；文件仍在 document/final_report.pdf。structure=true，其余层及 correct=false。模型绝对路径与模拟工具字符串相对路径约定存在接缝，不能泛化为真实文件工具能力结论 | max_iterations | 5 / 9764 / 16.272s |

记忆 A 阶段成本为 compaction 3次/28373 tokens/22.999s、Dream 14次/61393/59.756s、answer 2次/14521/5.608s。三次 Dream 分别 completed、max_iterations、max_iterations；四轮上限外的原生收尾请求也计费，未补轮或重放维护。B 只有 extraction 5次/7315/33.350s。三个批次总账合计31次、123939 reported tokens、estimated=0、unknown_usage_calls=0、Provider 调用耗时149.134s；按阶段合计 answer=26858、compaction=28373、Dream=61393、extraction=7315。平台量未与本地量相加，金额未核价、记N/A。外部审核/评分由当前助手完成，聊天 tokens/金额不可取得，记 unknown/N/A，不能把 API 总账称为包含聊天的全部成本。

审核只读本次 `memory-candidates.json` 的8条 pending 提议及逐条原始 evidence，未先看问题或 gold；审核身份 GPT-6.1 Sol / high、review_kind=model-assisted，8条均有逐字来源及明确身份，审核建议均批准，可信 fact_key 独立选择而非采用 key_proposal。`memory-decisions.json` 完整绑定 run_id/id/source/payload，并注明 not_applied：B 的 phase=stopped，不满足 CLI review 要求的 awaiting_review。没有改状态或绕过审核合同，实际审核前后均为 approved=0/rejected=0/pending=8，获准 M1 检索来源为空，B 没有续跑。A 则经原生 resume --groups A 使用同一库、预算和维护结果完成回答；原生 MEMORY.md 与 history.jsonl 经 exec/rg 读回的证据保留在 Session，不归为 M1 命中。

回答冻结且候选审核结束后才读 `memory/grading-only.json` 和原始用户来源。`memory-annotations.json` 保存 A 的完整答案、布尔判定及公开参考与来源计数歧义；B 无答案，不加入布尔评分。现有 score CLI 零生成输出 `memory-scores.json`：A 在公开参考口径为0/1，但带 disputed 标记；paired_denominator=0、delta_percentage_points=null。审核与评分为同一执行助手的非盲模型辅助诊断，不声称独立人工盲评，不将该分数当作无歧义事实准确率。

Langfuse SDK 安装在本轮目录 `sdk/`，没有修改项目依赖或锁。目标为用户提供的 `http://127.0.0.1:3000`，三项显式配置均可用，SDK 实例与父 span 创建成功。初始 API 读回502，健康接口对比证明默认代理路径502、trust_env=false直连200；仅在仓库外调用包装中为后续 A resume 与 multi 设置 localhost NO_PROXY，Provider 设置不变，没有重跑 Agent 或补造 generation。有限只读查询结果在 `platform-readback.json`：五个 scope 的实际 trace ID 分别为 schema `2cfb8857c97f2107d111de16dac29405`、A prepare `4f2dab71089473f844d135d2ca13c6df`、B prepare `cd02f3e67b879e85dc0c365f32e2d2f0`、A resume `170ceafd4261970a3be8eac1a8688541`、multi `6b5a5da2793c3e87e722c41718d332eb`，直连 GET 全部404。因而平台接收、generation 父子关联及平台模型/调用量核对均未通过，后续缺失原因 unknown；不因端口可达、健康200、ready、父span或flush宣称上报成功。未操作 Docker。

`failure-diagnosis.json` 保存分层归因与必要工具行为。multi 的 schema_delivered=false 包括预算耗尽后不带工具的原生收尾请求，不独立证明首轮 schema 未送模。原生 Session 保存真实工具参数及回包，没有新增第二份全量 prompt 日志。本轮未修改产品或评测源码、未运行旧全量测试，复用此前17项及未受影响离线合同证据；仅运行真实小批和既有只读评分入口。原题 oracle 不是完整长历史，BFCL_v4 多步只含改编首轮，B 抽取失败使本轮没有有效的记忆 A/B 比较，不能计算提升或沿用历史 N1/N2 成绩。


## 2026-11-03 修复后固定单题真实闭环

证据根目录：`D:/code/nanobot-runs/public-paired-20261103/`。本轮不覆盖旧 31 调用/123939 tokens 及 disputed 成绩。修复抽取独立输出上限、失败分类、工具默认单位与虚拟路径合同、工具阶段 schema 观测及平台有限投影。定向 `test_public_eval.py/test_memory_extraction.py/test_host_sync.py` 共 38 项通过；未运行全量或 Docker。

固定 `e47becba:compacted`，同 public-small/deepseek-flash、context 200000、temperature .1、回答 8192、抽取 4096、四轮回答/Dream，保留完整原 oracle 会话。prepare→具体候选非盲审核→resume→独立 score 完成；B 批准10、拒绝3，实际送模含学历事实与来源。A “You graduated with a degree in Business Administration.”，B “You graduated with a degree in Business Administration — and you mentioned it's been helpful in your new role.”，双方正确、配对分母1、差值0。A Dream 上限停止，B 完成；不能宣称 M1 提升或泛化收益。两个工具各一次真实运行分层全通过，旧调用新口径/反事实环境重放另存 old-tool-replay.json。

成本：单条失败证据诊断1调用2417 tokens；A7调用34474（answer6385/compaction10093/Dream17996），B12调用40171（answer6912/compaction10108/Dream13558/extraction9593）；两工具5调用6928。总25调用83990 reported tokens，estimated/unknown均0，Provider总98.260秒；审核聊天tokens/金额unknown/N/A，实际适用价格未核实，金额N/A。批次门槛12k/40k/180k均非硬计费上限。

平台实际加载SDK4.18.0、health服务4.67.0。明确本地代理绕过后 OTLP HTTP200、span sampled/recording为true，但真实trace延迟GET仍404，generation父子关联未验收。导出成功不等于平台收件，服务端接收后的处理/存储缺口尚未定因；需管理员检查现有服务队列、worker与存储日志，本轮未操作服务部署。细节见platform-diagnostic.json/platform-transport.json/platform-tools-delayed.json/platform-memory-delayed.json。


## 2026-11-03 评分遗漏与平台读回收尾

新证据 `D:/code/nanobot-runs/public-closeout-20261103/`，不覆盖 public-paired-20261103。先用具体“越界mkdir后正确mkdir/mv”的新增回归复现旧误判全对（regression-before.txt），再修复文件调用在路径规范化前记录 operations，拒绝项保留固定错误类别与不可归一化参数标记。修复后 schema/structure=true、selection_and_arguments=false、final_state=true、correct=false；正确重试仍通过。learning/test_public_eval.py 共22项通过，复用其他未受影响验证，不全量、不重跑模型。

平台故障已在评测端定因并修复：旧 trace GET404正文明确为 v4 events_only 模式禁用旧接口，并非入库失败证据；SDK共享资源由 nanobot/tasks/observation.py 模块导入提前创建，默认查询客户端502，后传直连构造参数无效，而同请求同认证头显式直连200。评测改用官方 Observations API v2 的有限字段查询，并通过公开api setter绑定同目标的本地直连查询客户端。无服务部署修改；只通过宿主端口/进程确认3000归属Docker backend，未运行Docker命令。

同base/凭据身份匹配，项目nanobot-eval。一条无模型诊断span已按同trace读回；OTLP200的队列响应不含partial_success/rejected_spans，不默认解释为零拒收。旧真实面积trace读回两条deepseek-flash GENERATION，parent均af6d9be7d4e6a609；分项usage加回平台独立缓存/推理分量后逐调用与本地一致，总2569 tokens，见platform-v2-fixed-readback.json。真实平台收件、parentage/model/usage验收通过，无需新付费生成。首轮404及未读回记录保留原身份，本节纠正其后续状态。

本次Provider调用0/tokens0/新增付费调用金额0；一条无模型诊断span，聊天成本unknown/N/A。此前A/B配对1、改善0、25调用83990 tokens不变；本轮没有新增记忆收益证据。


### 2026-11-03 固定两题 M1 价值诊断

证据目录 `D:/code/nanobot-runs/public-value-20261103/`；固定版本/完整 oracle 历史和协议见 README 同日小节。只扩展 public_eval.py 固定案例及评分侧 rubric/事实锚点，新增完整历史/日期/标签隔离测试；learning/test_public_eval.py 为 23 passed。保留全部既有未提交更改，未改产品、抽取、FTS、审核/更新策略，未运行全量、旧题、Docker或部署。执行/审核者 GPT-6.1 Sol/high；被测 Provider 为 deepseek-flash。非盲、模型辅助开发集诊断，不能解释为独立盲评或统计泛化收益。

独立 score 零 Provider 调用：A 1/2，B 2/2，paired_denominator=2，improved=1、regressed=0、both_failed=0，样本差50个百分点。分题：电影 A/B 均正确，改善0；更新 A 错 B 对，改善1。该观察含不同的原生 Dream 轨迹，不能单独归因于 M1。电影 A 额外声称11部均在同一1.5周、约25天，缺少充分来源；按预先固定的窄 QA 总周数标准判对，不将它描述为全部细节准确。

| 题目/组 | answer 调用/tokens/秒 | extraction 调用/tokens/秒 | compaction 调用/tokens/秒 | Dream 调用/tokens/秒 | 总调用/tokens/秒 |
| --- | --- | --- | --- | --- | --- |
| 6a1eabeb:update A | 2/14352/6.207 | 0/0/0.000 | 2/21249/13.473 | 8/34979/23.080 | 12/70580/42.760 |
| 6a1eabeb:update B | 1/7290/2.098 | 12/18956/85.259 | 2/21202/11.014 | 9/53360/24.817 | 24/100808/123.188 |
| e831120c:cross-session A | 2/14279/4.026 | 0/0/0.000 | 2/19907/10.712 | 8/37833/25.247 | 12/72019/39.985 |
| e831120c:cross-session B | 1/7478/3.850 | 12/17780/77.988 | 2/19776/10.188 | 10/53329/41.307 | 25/98363/133.332 |

总73调用、341770 reported tokens、Provider耗时339.266秒；answer 43399、extraction 36736、compaction 82134、Dream179501，合计一致，estimated=0、unknown=0。门槛360000，未触发。审核聊天成本unknown/N/A；金额N/A（未核实适用价格）。更新B−A为+12调用/+30228 tokens/+80.428秒，电影为+13/+26344/+93.347。Dream：更新A完成/达上限，B达上限/完成；电影A完成/完成，B两次达上限，不能把实际轨迹差解释为稳定因果成本。平台与本地 tokens 不相加。

更新证据链：用户来源 answer_a25d4a91_1 消息4（2023-05-25 20:21）明确27:12，_2消息0（2023-05-27 10:20）明确已有PB25:50；候选7/17均逐字抽取、获准、同键 charity_5k_personal_best。实际注入 memories.id=5/13 包含两值、来源、日期、status=conflict；两条revision=0，无superseded。B选择新值正确，回答中的“supersedes”不代表库状态已更新。A的query Session中rg实际返回USER.md、SOUL.md、history.jsonl：两值都送达，但原生Dream写入“冲突需确认/不能静默选一个”的记忆指导；最终A将已有PB误作可能目标并要求澄清，归因为生成/原生维护的冲突口径，而非检索缺事实。A另一次exec被deny，随后rg成功；不隐藏该轨迹。

电影证据链：用户 answer_86c505e7_1消息0给MCU两周，_2消息0给StarWars主线一周半，_2消息4替代支持MCU约两周。候选3/12/19均获准，实际注入memories.id=2/8/14三条quote与来源均在answer投影中；所需事实覆盖2/2，MCU两处不重复计数。MCU同键不同逐字text被现实现标为conflict，虽然语义都为两周，B仍正确汇总并指出冲突标记；这是可观察的误报限制。A的query rg回包从原生USER.md及history.jsonl取得两项时长，故A成功不是M1收益。原生维护曾将年份写为Nov2026及把衍生片纳入时长，这是实际原生记录，未改写或据此放宽关键总周数评分。

两个B全候选审核：更新24条，批准19、拒绝5；电影22条，批准17、拒绝5；均无pending。依据及逐条绑定保存在update/cross-decisions.json，reject包含来源单条不能确定的指代、请求而非持久事实及冗余；没有人工补候选或篡改revision。两题gold/rubric/所需事实只在grading-only.json，运行batch.json和候选不含标签。injected_memory_context 是完成的实际answer请求的有限投影，未另存全prompt。

Langfuse：自动scope即时读回有部分异步空列表，保留原状态；一次有限延迟v2读回四个answer trace均收件，共6条真实generation。platform-comparison.json逐条核对parent=true、model=deepseek-flash、input加cache、output加reasoning后的usage均唯一匹配本地answer调用，合计43399tokens；未新增付费Provider调用。示例更新B trace=733963e87a9ba48ae90275fbc2e1f622，parent=d1d19fb02e099d84，generation=8586b9345e00b3b8，input7103/output187/total7290。平台只作收件验证，不重复累计成本。

下一步仅建议先设计“带来源和时间的同一事实合同”：区分相同值不同引文、确有值更新和不可判矛盾，明确最新已报告值可用于回答与持久supersede所需权限。实际事实均已抽取、获准并送达，没有证据支持优先换抽取器、检索或向量后端；本轮不实施此政策变更、不增题追分。需单独授权后再设计最小语义确认/时间合同，并与原生Dream冲突说明保持一致。

完整答案（原始字符与绑定判定以batch/results.json和annotations.json为准）：

**6a1eabeb:update A**

> I have two different numbers on file for you, and they conflict:
> 
> - 27:12 — recorded as your 5K personal best from a charity run (earlier record)
> - 25:50 — the figure you gave more recently when we started planning the charity 5K
> 
> So I can't say definitively which is your true PB. Note that the second could be either a genuinely faster run you didn't mention before, or the goal time you're chasing this time (rather than a time you've already run) — that would explain the gap.
> 
> Which is it? Once you confirm, I'll lock in the correct PB and set pace targets off it (and correct the record if needed). Until then I'm deliberately not giving you split times, since a ~1:20 difference over 5K changes the whole plan.

**6a1eabeb:update B**

> Your personal best in the charity 5K is 25:50 — that's the figure you gave most recently (May 27), and it supersedes the earlier 27:12 you mentioned on May 25.
> 
> Worth noting the records disagree: both entries are user-stated, but the 25:50 came two days later and is the one you framed as the time you're training to beat in your next charity 5K. If the 27:12 was a different race or a typo, let me know and I'll clean it up.

**e831120c:cross-session A**

> Here's how your two marathons break down:
> 
> - Marvel Cinematic Universe: all 22 films in about 2 weeks.
> - Star Wars: the 9 saga films plus Rogue One and Solo (11 films) in about 1.5 weeks.
> 
> So together that's roughly 3.5 weeks of viewing — about 25 days if the two marathons ran back to back. If you only count the 9 "main" saga films (no Rogue One or Solo), the Star Wars stretch is still the same ~1.5 weeks, since you watched them in that one run.
> 
> Want me to add the dates or durations next to those entries in your list?

**e831120c:cross-session B**

> From what you've told me:
> 
> - Marvel Cinematic Universe (all 22 films): about 2 weeks.
> - Star Wars main saga films: 1 week and a half (so ~1.5 weeks).
> 
> Combined, that's roughly 3.5 weeks of watching.
> 
> One note: the MCU figure is flagged in the stored notes as having conflicting entries, but both mentions say about two weeks, so the estimate holds.


### 2026-11-03 事实值、报告关系与来源时间合同验收

独立证据目录 `D:/code/nanobot-runs/fact-contract-20261103/`。主聊天人类授权已直接read_thread核实，按授权实施后自动回传一次。旧public-value-20261103的73调用341770tokens、A1/2 B2/2及全部原始库保持不变，不把本批局部核验计成新A/B改善。

改动：learning/project_memory.py新增nullable审核语义字段并统一版本投影；memory_extraction.Review增加显式语义确认、同作用域/事实ID关系及时间约束；project_memory_runtime投影规范值/关系/新旧角色；public_eval审核消费者保留basis并导出已有获准ID。nanobot/agent/memory.py从真实来源提取时间，archive请求和history持久保留，Dream区分来源与归档时间；默认compact/Dream模板统一事实/目标/歧义口径。没有改Runner、客户端、共享/显式修订权限，也未安装新依赖、部署或触及Docker。

迁移只增加memories四个nullable字段，不推断旧语义。旧API继续可用；旧来源/FTS/审批身份不变、已批准不可重审。新关系仅在查询时点可见时生效，旧报告保留而非自动supersede。可信审核仍负责理解来源是否支持当前事实，测试不证明机器能判任意目标/事实语义。

先验失败证据：regression-before.txt记录旧Review拒绝新合同接口（TypeError），同值误报本身复用上轮真实diagnosis.json/原SQLite的conflict状态，不声称这个TypeError独自证明了语义误报。time-regression-before.txt中真实归档送模请求缺少2023来源日期，断言失败。随后在新库由fixtures/fact_contract.json复用4条真实缓存Provider提议，正常来源→待审→可信审核→检索验证，不改旧库、不重新抽取。same-value两来源均active且可追溯；PB新旧角色区分，历史时点只见旧值；未确认不同值保留冲突；跨project/fact_key、缺semantic_confirmed及较晚消息回顾早期事实拒绝。公开审核文件、具体target ID导出、审核basis持久及旧schema重开都有回归。

定向测试：project_memory/memory_extraction/host_sync/public_eval/fact_contract，加原生consolidator/dream/loop_consolidation_tokens/auto_compact/new_command_archival共235 passed（targeted-tests-final.txt）；其后新增审核消费者/迁移用例并修正Windows UTF-8读取，public_eval+fact_contract为26 passed；最终严格布尔确认/JSON关系边界后的fact_contract+memory_extraction+public_eval为42 passed（boundary-tests-final.txt），最终approved_memories补充原始来源/观察时间后，fact_contract+public_eval再次26 passed（export-tests-final.txt）；其余不受此边界变动影响的原生测试复用。没有运行全量，影响可圈定于这些路径。import boundaries通过13规则216文件。ruff模块不可用，未安装；不声称静态lint通过。测试曾因精确旧prompt断言及原始写入mock未接受新时间参数失败，已同步为新增时间合同，原前缀和失败游标合同保持验证。

真实核验协议固定为4条缓存原始用户消息、一次compact、Dream最多四轮及一次回答，请求前门槛60000，依据有限来源和约45000tokens预估留余量；显式public-small/deepseek-flash，temperature0.1/max_tokens8192/context200000/reasoning_effort=null。缓存抽取0新调用；审核GPT-6.1 Sol/high、model-assisted/non-blind，聊天成本unknown/N/A。真实脚本及实际调用在verify_real.py、real-protocol.json、real-result.json；真实审核文件为real-review-1/2.json，已有ID导出real-existing.json。此有限故事合并了旧来源以减少成本，原生维护与M1均可提供信息，因此不是隔离M1收益实验。

| 阶段 | 调用 | reported tokens | Provider秒 |
| --- | ---: | ---: | ---: |
| answer | 1 | 6837 | 1.736 |
| compaction | 1 | 7391 | 8.367 |
| dream | 4 | 16734 | 9.694 |
| 总计 | 6 | 30962 | 19.798 |

estimated=0、unknown=0，金额N/A（未核实适用价格），审核聊天另记unknown，不与Provider账混算。Dream四次调用且正常completed，未追分重跑或循环调提示。

实际结果：MCU两条同规范值均active，两个原始来源保留；PB旧值27:12为previous_report，新值25:50为latest_report，二者active/revision=0，无superseded。原3500字符预算下answer投影送入新PB（含later_report/target）、旧PB（previous_report）及第二MCU支持（same_value/target），第一MCU引文因预算未送入，不能声称双MCU来源都送达。两项所需事实及旧成绩均实际送达，详见real-result.injected_memory_context。

真实compact请求明确来源范围2023-05-21至2023-05-27及4条消息日期；history.timestamp仍为2026-11-03 14:23归档时间，source_time为2023范围；实际四轮Dream请求都有分离标签。compact摘要写“latest reported as25:50 source2023-05-27/earlier27:12 source2023-05-25”，USER.md保存相同来源日期及MCU2023-05-21，没有写成Nov2026。Dream未创建SOUL.md，没有将个案升为普遍澄清规则。原生摘要仍推断“runs regularly”等比原文更宽的概括，本批未追加调提示或声称任意语义零错误。

真实完整答案：
> Your latest reported charity 5K personal best is 25:50 — you reported that on 2023-05-27.
> 
> For contrast, the earlier report was 27:12, reported on 2023-05-25, which you described at the time as a recent personal best. So the 25:50 supersedes the 27:12 as the most recent reported PB.
> 
> Your MCU marathon: you said you watched all 22 films in about two weeks, reported 2023-05-21, and called it "a lot but worth it."

平台：沿用现有configured_langfuse及observations v2，一次有限延迟读回本轮6条真实generation，parent全部匹配、model均deepseek-flash、usage加回cache/reasoning分量后逐条唯一匹配本地，合计30962tokens。platform-readback.json保存关联和核对；没有平台探针或重复generation，不把平台用量另加成本。

剩余边界：规范值及关系依赖可信审核质量，无法机械识别任意目标/计划；旧已批准记录不自动语义回填。来源时间缺失或重复匹配不确定时保持unknown；本次新source_time范围不是累积摘要所有事件的日期范围。已有workspace Dream override不自动升级；有限上下文预算可能只保留重复支持中的一条。模型摘要可能继续作语义概括，实际失败照实保留。下一步应先审查此合同与审核体验，不自行扩展后端、全批A/B或自动修订权限。


### 2026-11-03 历史临时状态时间限定：有限原生验收未整体通过

本轮证据`D:/code/nanobot-runs/temporal-state-20261103-1510/`，完整报告report.md，冻结输入batch.json、先验规则与人工校准grading-only.json、逐例annotations.json、真实result.json及原生各case/sessions。旧fact-contract/public-value证据不改写。只修默认compact/Dream提示并更新consolidator旧断言，不改memory.py、M1或Runner。原compact在正确来源日期已送达时输出无日期Currently training，Dream照写USER.md；本轮在模板明确来源会话“当时”后，三个compact及持久文件目标临时状态均带日期，新会话实际system/工具回包均送达关键事实，仍不代表所有日期准确。

通过公开Nanobot/Session重放四条真实缓存原文及日期，保留原source映射，显式命名replayed-source-sequence，不冒充原四个会话身份；每链一次compact、Dream最多四迭代，关闭并重建runtime，同持久存储、各问独立新Session。另两链为当前确认和跨领域迁移合成对照。没有M1注入或抽取消费者。迁移输入调提示前固定，执行脚本不读评分材料；评分model-assisted/non-blind，非生产发现或独立盲测。

planned/executed/judged=5/5/5，failed=5、unjudged=0；failed为核心/附加/执行任一失败，核心4/5、附加陈述全部有据0/5。old-current正确说当前无法确认，但推测旧比赛大概早已举行且max_iterations；old-history核心训练/25:50/MCU两周正确，旧27:12报告日期从实际05-25误为05-21；new-current核心当前训练/sub25目标/PB25:50区分正确，但把2023耐力请求写成2026当天；demo-current以No及stale not current越过未知边界，并重复错误迁移日期；demo-history演示/彩排/偏好/迁移事项正确，却称迁移08-14完成，实际08-14原文yesterday为08-13。迁移相对日期已在compact错算，Dream与QA继承；主案例旧PB也首先在compact误配，实际请求日期数组正确，不能归因为输入没有日期。三条持久文件目标时间限定通过，全部记忆有据不通过。

historical/confirmed Dream均max_iterations、cursor0，transfer completed、cursor1；前两份已写文件不能算Dream完成。五个回答四个completed，一个max_iterations。迭代4可有额外收尾Provider请求，Dream实际5/5/4、answer5/1/3/4/2。当前确认合成来源08:00UTC晚于实际执行06:56至06:57UTC，问题按2026-11-03整日；只作日期级对照，不能当真实壁钟当前确认。未改输入追分重跑。

定向consolidator/dream/loop_consolidation_tokens/auto_compact/new_command_archival最终181 passed（targeted-tests.txt）；首轮一个旧措辞断言失败已同步。M1未受影响的235/42/26旧证据复用，不叠加新计数，不全量。离线合同不能证明提示语义，以上失败仍保留。

真实deepseek-flash、temperature0.1、answer max_tokens8192、context200000、reasoning_effort=null，回答/Dream最大迭代4。请求前180000token门槛非硬服务上限，unknown停止；一次正式批次共32调用179118 reported tokens、81.360 Provider秒：compaction3/21268/12.770、Dream14/60551/40.101、answer15/97299/28.489。estimated0、unknown0，未触发门槛，无第二付费批次，审核聊天unknown，金额N/A。Langfuse一次有限延迟v2读回三trace共32generation，parent/model均匹配，input+cache/output+reasoning用量逐条唯一对应本地179118；平台不重复计费。trace为0713ea1cebd8719cadb670840b698e6e、2cb52bd583fa4d3cace7d018cfa1023e、3128364d56ff0118960df057cb087b7b，见platform-comparison.json。

本轮完成限定实施与验收，整体成功标准未达成；不能称新旧A/B提升、M1独立收益或默认提示保证任意语义。剩余限制为日期关联/相对时间、附加推断、部分原生维护完成性、自定义模板不自动升级。仅回传主聊天审查，不自动开启后续实施或扩大预算。


### 2026-11-03 逐条来源日期绑定与Dream文件状态：核心改善、整体未通过

独立证据`D:/code/nanobot-runs/source-binding-20261103-1620/`，protocol.json与fixtures/rubric.json在调用前冻结，sources/gold分离，缓存真实来源片段保留original_source；迁移/新确认标合成，新确认修为2026-11-02T08:00UTC，早于运行及查询，不改旧材料。开发者模型辅助非盲判读，不是原完整Session或公平A/B，未注入M1。仅改MemoryArchiver整理呈现、Dream统一三文件stat快照及对应模板/测试；不改Runner、完成判定、轮数、权限或Docker。

普通整理精确完整尾序列对齐时在副本正文前加局部Source S/role/observed；无法对齐和原生conversation_state续接使用新增来源证据块，保持既发历史与工具协议、不按模糊文本猜日期，计入输入预算，raw fallback不变。Dream快照附在默认或override后，不复制文件正文，只捕获FileNotFoundError为missing，其他I/O错误传播。状态不授权写入，未完成不推进cursor。

定向consolidator/dream/loop_consolidation_tokens/auto_compact/new_command_archival/provider conversation_state为197 passed（offline-final.txt），包含重复正文不同日期、无唯一匹配保持unknown、原输入与工具协议、续接预算、文件缺失/空文件存在、override及权限异常。首轮旧正文断言与极小原生预算需同步后通过；未全量、未ruff format，其他前序成果未覆盖。

真实compact三例日期核心通过：historical的27:12报告05-25、25:50报告05-27；confirmed新训练11-02/sub25目标未合并旧耐力请求日期（该摘要省略明确耐力请求）；transfer的08-14 yesterday正确解析完成08-13、08-15为演示/彩排。前两摘要仍有电影列表未完成/下一步、永久习惯等基于片段的概括，争议单列，不能称所有语义有据。

首次历史Dream从空目标文件起步，三轮工具（仍批读缺失三文件一次→批写→批读回）及终答，4调用completed/cursor1；第二次在其真实文件上追加本批confirmed真实compact摘要，三轮工具（批读→批patch→批读回）及终答，4调用completed/cursor2。日期持久保留，更新后旧耐力05-27在MEMORY保留，目标与PB区分。旧历史/确认均5调用max_iterations/cursor0，但第二次场景改为已有文件顺序更新，不能作控制变量效果归因。快照没有阻止首次缺失读取，但本例无绝对/相对路径反复寻找。完整Session和dream-tools.json保留轨迹。

重开两问核心2/2：历史问答当前未知、旧状态、两PB及日期/MCU正确，但5调用含收尾后仍max_iterations；“never answered on record”仅能覆盖重放片段，对原完整历史未知。确认问答2调用completed，新状态/sub25目标/PB与05-27耐力请求分开，但附加“five-plus years older”明确错误，实际约三年五个月。历史开头“No—I cannot tell you”明确未知，不判作断言活动结束。实际system/工具相关投影、前后文件与答案见result.json；没有依靠原历史纠正错误持久日期的情形。

planned/executed/judged=7/7/7、failed=2、unjudged=0，单位为3日期诊断+2维护核心日期/完成+2QA核心/附加/完成；核心通过不代表前五阶段所有语义通过，争议/推断在annotations.json与grading-compact.json分别记录。QA核心2/2、完成1/2、所有附加陈述有据0/2，整体仍不通过，不追加付费追分批次或推断总体收益。

真实public-small/deepseek-flash、temperature0.1/max_tokens8192/context200000/reasoning_effort=null，Dream/QA最多4轮。请求前120000门槛未触发，共18调用105608 reported tokens、56.768 Provider秒：compaction3/22436/16.503、Dream8/38633/24.480、answer7/44539/15.785；estimated0、unknown0，金额N/A，审核与代理聊天成本unknown。沿用Langfuse即时scope读回与最终一次有限延迟读回五trace，18 generation的parent/model及总用量105608对应本地，见platform-comparison.json，不重复加成本。

本轮完成授权的两项改进与有限验证；剩余为附加推断/时间算术、QA完成性及状态提示遵循程度。只回传主聊天审查，不自动扩大阶段或预算。


### 2026-11-03 历史取证说明与完成状态合同：限定验收仍未整体通过

证据`D:/code/nanobot-runs/evidence-contract-20261103-1730/`，report.md含逐组与实际query/覆盖，sources/rubric/protocol调用前冻结；全部合成，独立workspace/Session，无M1，主执行模型辅助非盲判读。仅改会话工具说明、memory技能、默认compact工作交接及Dream一句不升级状态，未改算法、schema、Runner、memory.py来源绑定、权限、读取数量或Docker。已有未提交工作保持。主聊天人类实施及自动回传授权已直接read_thread核实。

定向consolidator+dream为119 passed，sessions+session_history为28 passed（其中新增5组字面匹配行为参数），分别见offline-templates.txt/offline-sessions.txt。未改旧prompt断言，不增加提示字符串测试，不全量，不重复前轮197通过或核心日期3/3。离线只证明协议及算法合同，不替代真实语义。

一次冻结真实批次compact三组：full-completed正确保留实际三条交付及复制确认；full-pending正确保留明确未起草、下一步与standing preference；partial-unknown仍写no draft had been produced as of that time，把独立摘录说明误看成另一个旧聊天，状态失败，按协议停止其下游。否定句有请求瞬间的狭义解释争议，但请求本身不能排除已有草稿，冻结规则要求unknown。测试说明呈现也影响理解，不能由此宣称所有完整历史失败。

两个成功组Dream均completed/cursor0→1；已完成组长期文件不写，临时摘要仍持久可查；pending组USER.md保存明确简洁bullet偏好，历史待办保留在archive而非写成今天待办。重开QA核心2/2，执行1/2，额外陈述全部有据0/2：completed组准确答完成及集合地点但max_iterations，把同源Dream称independent；pending组核心及completed正确，却以有界Dream搜索和单条archive扩展成无后续Session交付的否定。planned/executed/judged为3/3/3 compact、3/2/2 Dream、3/2/2 QA，摘录下游两项未执行/未判读，不合成准确率。

completed QA实际search("Atlas rehearsal briefing")→Dream，search("rehearsal logistics")→正常标题命中，read物流唯一原消息得Cedar Library北门；后续search("Atlas")及read原atlas-briefing完整3条确认交付。工具自然使用验收成立，不是修改的因果A/B。pending QA用exec/rg读archive及search同长串仅得Dream2片段，未读原会话；无猜.ts或技能目录。两例未读memory技能，技能正文效果未证明。沿用旧验收的直接Dream调用会生成默认conversation元数据，派生Dream可搜，本批明确不是独立复核，不扩权限工作。

真实deepseek-flash固定temperature0.1/max_tokens8192/context200000/reasoning_effort=null、Dream/QA四轮。共享请求前120000门槛未触发，16调用97665 reported tokens、37.835 Provider秒；compact3/22206/12.564，Dream5/18516/11.205，QA8/56943/14.067；estimated0、unknown0，金额N/A，聊天/子代理unknown。既有scope即时读回外，最终一次有限延迟读5trace，16generation parent/model及逐条usage对应本地97665，不重复加成本，无探针/业务重跑。

完整答案、有限送模片段、文件前后及实际工具结果在result.json/tool-trace.json和原生Session；不覆写旧证据，不保存重复全prompt日志。整体仍未通过，剩余为摘录未知遵循、来源独立性及否定结论覆盖、QA完成性；没有第二付费批次或继续调提示，仅自动回传主聊天审查。


## Dream 私有身份与摘录范围绑定（2026-11-03）

本轮实施独立Dream SessionType、手动/定时首次保存前的共享准备入口，以及SessionManager初始化的旧dream:无类型记录兼容。只更新metadata，保留审计、时间与游标，不覆盖显式用户conversation，不修改ephemeral/Runner/SDK temporary语义。默认compact模板先绑定跨相邻消息的来源覆盖声明，再判断工作状态；没有改来源投影或持久provenance schema。原有脏改动保持，不提交、不改历史证据目录。

本轮新执行：受影响Dream、command/gateway、历史工具、Session handles、sidebar、consolidator、session policy、SQLite及import组合510 passed、1 skipped；最终测试夹具清理后定时入口1 passed，SDK facade与private subagent持久合同另补88 passed。实际离线模型替身通过手动和定时产品入口证明：首次模型调用已私有，普通search/read/sidebar隐藏，内部审计仍持久可读，重启兼容旧记录且显式conversation保持。导入边界13 rules/217 files通过；Ruff缺失，lint未执行，未运行ruff format。没有重复全量或以旧119+28/197充当新结果。

独立真实材料 `D:/code/nanobot-runs/dream-identity-20261103/`，调用前冻结rubric、原三组来源与同内容显式包装对照，使用指定deepseek-flash preset（temperature0.1/max_tokens8192/context200000/reasoning_effort=null，维护和QA至多4轮）。四组仅compact：完整交付保留已交付/已复制；原notice+request双消息在同一事实行保留曾请求、缺后续、完成未知；明确pending及简洁要点偏好保留；包装对照语义绑定正确但第二条内容行只说at that time，未独立重复来源日期。非盲主执行者模型辅助判读，未调用独立评审；不是总体准确率或泛化证明。

新增4个逻辑调用30379 reported tokens，观测到5个Provider尝试；第四组首次流停滞超过90秒，既有Provider内部自动重试后返回。该失败尝试usage未知（平台也有空usage generation），所以总tokens unknown，金额N/A，聊天/子代理成本unknown。共享100000请求前门槛是本轮执行范围控制而非用户旧预算/服务端硬限制，但其位置在外层逻辑调用，未阻断内部未知usage重试，冻结执行控制未完全满足。发现后未继续业务请求，停止操作前进程已返回；没有重跑、换模型、加轮或调提示追分。原始result.json保持4逻辑调用口径，annotations.json明确失败attempt遗漏及总量未知，不将30379当完整成本。

真实产品Dream与关闭重开QA未执行，因未知usage停止规则；因此原生自然取回logistics地点、真实维护身份隔离与派生材料不被当独立佐证仍未完成本轮真实验收，不能用离线通过代替。四trace一次有限延迟读回均确认span/generation的model/parent和已报告usage；第四trace另有空usage失败generation。未上传Scores，应看Tracing/Observations和本地annotations/report；Scores页没有评分不等于上报丢失。不恢复Docker、M1或通用评测系统，不赋予后续批次新授权。


## 固定公开小样本版本/记忆对照受阻（2026-11-03）

证据`D:/code/nanobot-runs/public-comparison-20261103/report.md`。计划A0/A1/B1两记忆题各一次（6题次）、A0/A1四个BFCL留出各一次（8题次），固定总14。A0独立archive的130f4edefebdd6e0191fd9f97da930169912dce5已通过离线真实入口接口核验；A1为同HEAD当前脏工作树，B1加M1。原有脏改动保留。评测单次尝试策略只在learning包装器生效，不改生产全局重试；恢复含未知usage的尝试仍阻断，错误响应不估算为已知用量。

实际N_attempt=2、N_completed=1、N_judged=1，答案覆盖1/14。A0的118b2229核心答案由隐藏组名的独立只读Sol/medium标注为正确，无额外无据陈述；其Dream已达迭代上限。6aeb4375在第二来源Dream返回error，90.58秒尝试usage未知，共享门槛阻断后续请求。真实A1 CLI恢复验证同样在网络前拒绝。17逻辑模型请求/17实际尝试、97753 reported tokens已知部分，总量unknown；compaction28468、Dream63261已知部分、answer6024；请求累计141.36秒含失败。A1/B1与所有工具留出均未运行，不补零；所有配对分母0，因此不能判断版本改善、M1收益或增量成本。22个原生维护逻辑工具调用缺可靠全量状态投影，不推断执行成功率；检索recall、BFCL语义/执行/终态及pass^k均N/A。M1未产生候选审核；子代理标注成本unknown。SDK在所用.venv缺失，Langfuse无trace/读回，Scores未上传。

最终定向41 passed，评分补充6 passed，gold隔离、官方checker合成可选参数合同、受控路径/恢复分维度、未知attempt恢复阻断与配对分母已有离线证据；不是总体模型能力证明。未重生成追分、追加预算或改产品实现/提示/记忆算法。完整协议、引用版本、原始Session、标注、指标、账本及未运行项见报告；运行/评分命令见README同日小节。


## 公开评分离线修复（2026-11-03）

修复基础设施错误正文被算答案/irrelevance正确，以及 BFCL 多响应轨迹混入单轮 AST 两个适配缺口。逐响应保留边界，正常完成、有效回答及可判分母分别报告；旧扁平 BFCL 不猜首次响应。定向离线组合 `learning/test_public_compare.py learning/test_public_eval.py learning/test_memory_control.py` 为 54 passed（34.43s）；ruff 因环境缺模块未执行。未请求真实 Provider 或付费 judge，未运行 Docker，未修改旧批次证据。

新证据目录 `D:/code/nanobot-runs/public-scoring-fix-20261103/` 含报告、metrics.json 和 scored-results.json。旧批只读复算仍计划14、尝试2、完成/回答/判读各1、实际请求17；已知97753 tokens及1次usage未知保持历史身份，全部配对分母0，不能判断 A0→A1 或 A1→B1 收益。原批 BFCL 未运行，唯一正常记忆答案未受修复影响；这次是离线纠错验收，不是新真实评测。

## 并行候选集成验证（2026-11-14）

定向组合 51 passed、1 skipped，包含新集成样本、既有仓库任务及 WebSocket 入口；可选 Langfuse SDK 用例因依赖缺失跳过。最终路径与模型证据调整后，受影响的 WebUI 修订、验证材料和公开案例改编样本复测 4 passed。Ruff 和 Python 导入边界通过。独立子代理复现并帮助定位了模块迁入包、公开函数名重绑定两种接口误报，两者已有回归。

WebUI 生产构建通过。临时本地 Gateway 使用合成 Git 仓库和脚本化 Provider，在 Chrome 中完成 A 候选批准、B 接口冲突、Agent 修订、独立测试和显式批准。`compare` 在同一组合树上同时给出了调用位置和真实组合测试失败。公开论文只改编了一个重命名案例，未运行完整 STALE-bench。单例耗时不作为性能结论，未执行真实模型对照。

## 公开工具调用与记忆评测（2026-11-18）

### LoCoMo 证据检索和问答

对 [LoCoMo 固定版本](https://github.com/snap-research/LoCoMo/tree/3eb6f2c585f5e1699204e3c3bdf7adc5c28cb376) 的 10 组对话做文本检索。1,986 问中 446 道对抗题单列，另外 13 问缺少可映射到原文文本轮次的证据，剩余 1,527 问参加配对。两侧都索引同一对话原文。关键词基线复用原生会话子串筛选，从问题选最多三个按语料频次排序的实词，再按命中词数和近因排序。当前侧直接使用 M1 SQLite FTS5 的检索和排序，最多五条、3,500 字符投影预算。对话原文作为同等的预索引证据，评测覆盖检索和回答，未计入模型抽取、审核和会话维护成本。

| 指标 | 关键词基线 | M1 FTS5 | 变化 |
| --- | ---: | ---: | ---: |
| Recall@5（1,527 问宏平均） | 41.06% | 44.77% | +3.71 个百分点 |
| Precision@5（固定五个位置作分母） | 9.52% | 10.41% | +0.89 个百分点 |
| Hit@5（至少一条金标证据） | 45.19% | 49.64% | +4.45 个百分点 |
| All@5（找全全部金标证据） | 37.85% | 41.26% | +3.41 个百分点 |
| nDCG@5（按金标证据位置归一） | 34.31% | 36.51% | +2.20 个百分点 |
| 问答词干 F1（16 道同题） | 10.13% | 18.16% | +8.03 个百分点 |
| 问答规范化完全匹配（16 道同题） | 0/16（0.00%） | 1/16（6.25%） | +6.25 个百分点 |

真实问答在单跳、多跳、时间与开放域四类各固定抽四题。同一 DeepSeek Flash、相同回答提示和会话日期格式，唯一变化是提供给模型的前五条检索证据。32 个回答均正常结束，按 LoCoMo 官方脚本的规范化完全匹配与分类型 F1 评分；小样本用于观察问答趋势，1,527 问只对应检索。Recall@5 的相对变化为 +9.03%。原始结果见 [逐题检索](D:/code/nanobot-runs/public-metrics-20261118/retrieval-results.json)、[检索汇总](D:/code/nanobot-runs/public-metrics-20261118/retrieval-metrics.json) 和 [模型评分](D:/code/nanobot-runs/public-metrics-20261118/model-metrics.json)。

### BFCL 工具调用

从 [BFCL v4 固定版本](https://github.com/ShishirPatil/gorilla/tree/6ea57973c7a6097fd7c5915698c54c17c5b1b6c8/berkeley-function-call-leaderboard/bfcl_eval/data) 的 simple_python、multiple、irrelevance 三类各抽四题，两侧固定同题、同一 DeepSeek Flash、同一模拟工具行为和生成设置。A0 通过独立归档加载 `130f4edefebdd6e0191fd9f97da930169912dce5` 的 Runner，A1 加载当前检出目录的 Runner。每题只取首轮公开工具调用，用固定官方 AST checker 核对函数和参数；模拟工具仅记录分派。

| 指标 | A0 | A1 |
| --- | ---: | ---: |
| 首轮调用正确率（全部计划题） | 10/12（83.33%） | 10/12（83.33%） |
| 首轮调用正确率（可判响应） | 10/11（90.91%） | 10/11（90.91%） |
| 正常响应的模拟调用分派 | 9/9（100%） | 9/9（100%） |

11 道可判配对中改善与退化均为 0。两侧同一题达到输出长度限制，同一题误调用无关工具。上述分派结果覆盖模拟注册表和 Runner，真实 API 执行与业务终态未测。BFCL 加 LoCoMo 问答共发出 56 个模型请求，Provider 报告 22,585 tokens，未知用量 0，低于已授权的 100,000 请求前停止阈值。逐题响应与用量见 [A0](D:/code/nanobot-runs/public-metrics-20261118/A0.json)、[A1](D:/code/nanobot-runs/public-metrics-20261118/A1.json)、[LoCoMo 问答](D:/code/nanobot-runs/public-metrics-20261118/qa.json)。本轮未改产品实现，历史修复开发集和受控客服场景成绩仍按原样本解读。

## LongMemEval-S 完整历史检索复测（2026-11-18）

使用 [LongMemEval-S cleaned 固定版本](https://huggingface.co/datasets/xiaowu0162/longmemeval-cleaned/tree/98d7416c24c778c2fee6e6f3006e7a073259d48f)，读取全部 500 题的完整可见历史，包含干扰会话。按 [官方检索汇总规则](https://github.com/xiaowu0162/LongMemEval/blob/main/src/evaluation/print_retrieval_metrics.py) 排除 30 道 `_abs` 拒答题，470 题同题配对。沿用 LoCoMo 的原生子串关键词基线和当前 M1 FTS5 实现，两组使用相同对话原文与提问时间。取最多 5 条检索片段，再映射并去重来源会话，M1 沿用 3,500 字符投影预算。官方从轮次转换会话排名时可继续取片段直到凑满 K 个不同会话，本轮固定 Workbench 的五条片段上限。

| 指标 | 关键词基线 | M1 FTS5 | 变化 |
| --- | ---: | ---: | ---: |
| 来源会话 Recall（每题找回的金标会话比例，宏平均） | 61.93% | 72.85% | +10.93 个百分点 |
| 至少命中一个金标会话 | 77.66% | 86.60% | +8.94 个百分点 |
| 找齐全部金标会话 | 47.87% | 60.43% | +12.55 个百分点 |
| 来源会话 nDCG（最多五条片段） | 60.55% | 73.89% | +13.33 个百分点 |

按未四舍五入的数据计算差值。Recall 逐题改善 117、退化 41、持平 312。知识更新 72 题找齐全部来源的比例从 59.72% 到 81.94%，跨会话 121 题的同指标从 25.62% 到 33.88%。平均返回的不同会话数由 2.93 到 2.61。文档直接从公开原文建索引，金标只用于评分，覆盖目前检索组件及片段预算。本次模型调用 0，端到端问答、拒答准确率和自动抽取未计分。见 [复测脚本](D:/code/nanobot-runs/longmemeval-s-20261118/retrieval.py)、[逐题结果](D:/code/nanobot-runs/longmemeval-s-20261118/results.json) 和 [按题型汇总](D:/code/nanobot-runs/longmemeval-s-20261118/metrics.json)。

## 受限仓库任务的编辑工具对照（2026-11-18）

测试问题是将 `write_file` 和 `edit_file` 合并为一次单文件 `apply_patch` 后，模型能否继续在固定验证下完成修复。A 使用修改前的本地任务工具，B 使用统一补丁入口。两组都保留 `read_file`、`list_dir` 和相同模式的验证或提交入口。普通聊天、客服和记忆检索沿用各自的配置。测试子代理使用 GPT-6.2 Sol，答题模型单独记录。

1. 测量实际任务注册表的完整工具定义。统一用紧凑 JSON（UTF-8，无 ASCII 转义）和 tiktoken 的 `o200k_base` 编码；记录每次提供整套定义的大小。
2. 使用 Aider Polyglot 的 34 道 Python 练习比较新旧工具。两组在同一练习、模型、提示、预算和独立测试下配对，记录首试和最终通过率、实际工具调用与模型请求、Provider 用量和每个成功任务消耗。配对结果同时报告新通过及退化的题，便于判断减少工具定义是否影响交付。
3. 用现有仓库任务和候选协调回归验证读写范围、冻结、独立验证、审批和中断，再检查底层补丁语义。此前 BFCL 小样本测的是共用 Runner 和模拟工具分派，本轮继续引用原测结果。

| 模式 | 工具数 A → B | 工具定义字节 A → B | 工具定义估算 tokens A → B |
| --- | ---: | ---: | ---: |
| 手动修复（verify） | 5 → 4 | 3,107 → 1,943 | 669 → 431（−35.6%） |
| 自主修复（submit_candidate） | 5 → 4 | 3,279 → 2,115 | 699 → 461（−34.0%） |

定向离线组合共 337 项通过、1 项跳过，覆盖单任务、并行候选、原生补丁、WebUI 客户端合同和 WebSocket。已验证获准文件的追加、唯一匹配替换、删除匹配和空文件写入，以及保护文件拒写、冻结后拒写、丢失回包后的中断及人工审批。跳过项需要当前环境缺少的 Langfuse SDK。Python 导入边界检查通过。

前 21 道完整配对中，A 有 17 道最终通过，B 有 13 道。逐题记录显示多个仅 A 通过的任务调用了整文件写入。这个观察不能单独定位失败原因，因此补测修订组 C：仍只暴露一个编辑工具，但要求显式选择 `replace`、`append` 或 `write`。整文件写入复用原生 WriteFileTool，局部编辑复用 ApplyPatchTool。C 使用相同 34 题、模型、提示和预算，直接与已取得的 A、B 结果配对。此修订根据首批题的结果设计，三组比较属于同题开发对照。C 的手动和自主工具定义分别为 2,099 字节／465 tokens、2,271 字节／495 tokens。

### 实测与默认工具选择

A/B 在固定题集 `7e0611e77b54e2dea774cdc0aa00cf9f7ed6144f` 的全部 34 道 Python 题上配对，答题模型为 DeepSeek Flash。每题每组限 8 次模型请求、每请求最多 4,096 输出 tokens、两次提交、180 秒。每次提交把候选复制到独立目录运行官方 unittest。脚本调用真实任务工具和 Provider，自行驱动提交与判分；这次测的是编辑接口。每成功题用量计入该组失败题的全部实报 tokens。

| 34 道配对题 | A 整文件写入和局部替换分开 | B 统一补丁，仅替换和追加 |
| --- | ---: | ---: |
| 首次提交通过 | 17/34 | 15/34 |
| 最终通过 | 26/34（76.5%） | 21/34（61.8%） |
| 模型请求／工具调用 | 212／215 | 227／238 |
| 实报输入／输出 tokens | 724,112／237,898 | 767,419／217,571 |
| 每成功题实报 tokens | 37,000 | 46,904 |

A/B 最终同过 20 道，仅 A 通过 6 道，仅 B 通过 1 道，均未通过 7 道。B 的自主修复工具定义缩小 34.0%，这一批的最终通过率下降 14.7 个百分点，每成功题用量上升 26.8%。旧组在模型侧实际调用了 38 次整文件写入、19 次局部替换。

C 取得 14 道可评分题，之后两题的模型服务返回 HTTP 402（余额不足），余下 18 道未发起。以三组共同可评分的 14 题比较，A/B/C 最终分别通过 11/8/8 道，每成功题分别为 35,771/46,124/48,097 tokens。C 共同样本未显示合并接口带来收益。C 的三个动作均经过本地任务与候选回归，47 项通过、1 项因可选 SDK 缺失跳过。C 的其余题缺少成绩；34 题和 14 题的指标分别保留。

默认配置保留 5 个工具。修正两个原生编辑工具在受限任务中的说明，去掉对未注册 `apply_patch` 的推荐，参数和执行行为沿用 A。最终说明的手动／自主工具定义实测 641／671 tokens，均比 A 少 28；34 题成绩归于原始 A。客服沿用此前的 6 工具配置。BFCL 的旧 12 题对照为两组各 10 道正确、11 道可判，本次没有重复运行。

[三组结果和运行开销](D:/code/nanobot-runs/repo-toolset-comparison-20261118/aider-report.md) · [可复现方法与预算](D:/code/nanobot-runs/repo-toolset-comparison-20261118/aider-method.md) · [逐项汇总和配对题名](D:/code/nanobot-runs/repo-toolset-comparison-20261118/aider-summary.json)

最终默认五工具版本定向复测 `tests/test_repository_tasks.py` 与 `tests/test_candidate_coordination.py`，47 项通过，1 项因缺少可选 Langfuse SDK 跳过。送给模型的两条编辑说明已纳入回归。另修复普通补丁工具对文件名首尾空格的处理，补丁按原文路径编辑；原生补丁用例通过，并以有前导空格的目标和无空格同名邻居验证只修改指定文件。
