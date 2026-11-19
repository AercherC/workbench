# 扩展修复评测协议

> 历史参考，非执行计划。Docker 路线已取消；本文的命令、旧授权、预算和当时状态只用于解释历史结果，不得据此启动服务、运行批次或安排验收。当前范围见 [learning/README](../../README.md#当前范围)。

归档说明（2026-10-25）：本材料已合并或降为参考，不再独立维护。当前设计、步骤与测试合同以 [主文档](../../README.md) 为准，已执行结果以 [基线页](../../BASELINE.md) 为准。

历史范围（2026-10-25）：本页保留冻结修复题本、20 题开发基线和旧提醒实验协议；提醒机制只有离线／scripted 证据，真实 B 组及 holdout 尚未执行。未执行的真实批次模板和保留集规划已删除，旧批次预算不滚动复用。

2026-10-24（Asia/Shanghai）。新增题本为 [real_bugs_expanded.json](../../real_bugs_expanded.json)，版本 real-bugs-expanded-v1；任务材料、依赖配方、候选排除和逐题原始验收在 `D:/code/nanobot-runs/expanded-baseline-20261024/`，实际完成情况见该目录 REPORT.md。旧 real-bugs-v2 三题及其 3/3、98,236 reported tokens、0.0321375 USD 峰值单价估算费用保持历史身份，不计入新增题本。准备阶段真实 provider 请求为 0；随后单独授权的20题开发集真实批次已完成，结果见下节。未来保留集150 trial 尚未执行，也没有获得预算授权。


## 2026-10-24：20题开发集真实探索结果

唯一新增授权批次已完成：冻结20个dev各1次，deepseek-flash、temperature=0、reasoning_effort=none、40轮、实际每请求cap4096；总4000000 tokens、估算费用停止阈值5 USD、Agent绝对时限7200秒。逐题原镜像和tmpfs_exec=true均写入实际configuration，串行新候选/ephemeral会话，清理后独立grader。只执行一个真实批次，无付费smoke、重采、holdout或B组；授权已执行完，不滚动使用剩余预算。

实际N_plan=20、N_attempt=20、N_valid=20、N_invalid=0、N_pass=18，有效失败2；未启动、未知、未解释漏项均0，无预算停止。输入2,519,971、输出43,491，合计2,563,462 tokens，全部reported；按既定峰值cache-miss单价估算0.8081805 USD，不是账单。工具297/327成功、30失败、0未知；逻辑模型请求318。Agent+清理+grader逐题耗时总和1182.349秒、中位数44.1455秒，包括失败开销，不含准备和整段平台核对耗时。

失败为Scrapy-3与Luigi-5，均SDK max_iterations、runtime_error、valid/fail，清理成功且原始用量完整；分别出现8次与33次连续相同exec诊断，错误补丁未消化已知测试反馈。完整逐题数据、公开失败分析、预算/隔离条件和最多一个尚未实施的“无新信息诊断循环有界提醒”候选见 [本批REPORT](D:/code/nanobot-runs/expanded-dev-baseline-20261024/real-20261024T023833519258Z/REPORT.md)。现有上游已具备工具错误回灌、迭代收尾、外部检索及越界重复限制；此候选不能被宣称已实现或能保证修复两题。

计划/本地/官方SDK对账、逐项平台完整output/score/total usage读回通过。额外只读核对确认输入+分列缓存、输出和总量与SDK一致，327个工具终态及闭合状态对齐；没有额外模型或实验写入。模型别名未锁定权重，此20题来自3个开发仓库，各仅一次，90%只描述本批开发探索，不代表保留集、重复稳定性或广泛泛化。旧三题成绩、70题确定性准备和两次scripted记录保持独立；50个holdout真实请求仍0。

本轮未修改learning实现、核心/provider、生产依赖、题本或评分政策；只新增授权启动/只读汇总材料并更新文档，无需代码测试，不重复70题或旧矩阵。完整保存结果位于 `D:/code/nanobot-runs/expanded-dev-baseline-20261024/real-20261024T023833519258Z`。

## 选题、分组与公开材料

候选来自官方 BugsInPy 公开元数据与其上游提交。先固定项目顺序和数字 bug ID 顺序、每仓库最多10题、轮转取满70的规则，再做环境准备和确定性准入；规则原文、下载归档和逐项排除在证据根 SELECTION.md、candidate-metadata.json、exclusions.json。模型成绩不参与选择。旧 tqdm-1、tqdm-3 及同布尔缺陷家族的 tqdm-5 未纳入；PySnooper 未作为候选，避免旧题衍生。

最终开发集20题来自 Cookiecutter（3）、Luigi（9）、Scrapy（8）；保留集50题来自 Black（9）、thefuck（9）、Tornado（9）、youtube-dl（9）、tqdm（5）、FastAPI（9）。共9仓库，单仓库最多9题。按固定 seed=20261024 对任务数恰为20的完整仓库子集列表稳定打乱，取第一个作为开发集，其他仓库为保留集。整个仓库作为模块/近重复分组的保守上界，因此两个 split 无共享仓库，任何同模块或同修复家族也不跨 split；相同 fixed 提交未重复计题。公开题可能存在训练污染，不能声称模型未见过。

开发集将来可用于研究失败和调整机制；冻结保留集只用于预先声明的正式比较，不依其模型结果调参或替题。准备者查看参考用于建立确定性 grader，不是模型盲测。题目标签说明定位、数据解析、状态/控制流、多条件、异常边界及实际跨模块修复；文件数量不作为难度分数。

每题导出完整无 Git 历史的初态和参考态，上游修复测试公开到候选中，并在外部 checks 中独立保存。Agent 只收到问题、公开命令及初态源码；不收到答案提交、参考目录、gold diff 或未来 Git refs。grader 从只读外部 checks 覆盖测试，修改公开测试或配置仍是有效失败。参考候选由相同初态仅叠加允许实现范围，遵守与 Agent 相同的文件边界。Black 的 `_black_version.py` 是无 Git 构建所需的显式固定版本产物，不包含答案。

## 运行条件和验收

复用原 Runner、provider、SDK、五个容器工具、usage 计数、预算门槛、归因和 Langfuse 实验。仅 learning 薄层增加独立题本选择、按题镜像/命令/允许路径及固定请求 cap；未改 Nanobot 核心或生产依赖。旧三题仍是默认题本，旧默认自动 cap 推导不变。

任务依赖在8个可复用 Docker 镜像变体内准备，共用原 Python 3.8.20 基础镜像，按实际不兼容的 pytest、Starlette/Pydantic、Black 和 Scrapy 依赖划分，未在 SDK venv 或 Conda base 安装任务依赖。具体 Dockerfile 和实际解析的依赖版本由各题 environment_recipe、resolved_dependencies 指向。Tornado 任务镜像移除了 Luigi 依赖带入的全局新版 Tornado，任务导入候选项目源码。构建目录专用，Dockerfile 无 COPY 项目/证据/参考/凭据操作。

每题固定2 CPU、512 MiB、128 PID；Agent 根只读、非 root、64 MiB tmpfs、cap-drop ALL、no-new-privileges、network none，唯一挂载为候选 `/work`。无宿主 shell、exec_session、MCP、子 Agent、Docker socket 或密钥转发。文件工具和公开测试使用同一候选、Python 3.8.20 与 `/bin/sh`。扩展题显式tmpfs_exec=true，使测试生成的临时hook脚本可执行，与grader临时目录执行语义一致；旧三题默认挂载选项保持不变。首次开发题接缝暴露默认noexec导致PermissionError，修复后只重验该接缝，两次原始SDK记录均保留，不把失败尝试称通过。该选项只改变Agent临时目录执行标志，grader镜像、检查、源码及运行参数未变，故复用70题确定性验收，不重跑全部任务。命令最长120秒，控制等待另留30秒；独立 grader 单阶段最长120秒，两版本须保持同题条件一致。SDK/控制器仍在宿主 Python 3.13，Agent 清理确认后才运行独立 grader。

逐题准入必须是相同环境下初态目标产生真实执行失败，参考候选通过目标与邻近完整回归文件。缺依赖、测试收集、参数或夹具错误不算缺陷复现；pytest 捕获的 ERROR 级业务日志本身不属于环境错误。初态断言失败后由缺陷引发的清理错误保留真实失败。扩展 grader 对已经包含目标的完整回归文件不重复前置执行目标，避免污染模块全局状态；旧题本目标组合保持原合同。逐题 JSON 保存实际 Docker/pytest 命令、退出码、stdout、stderr 及边界/参考评分结果。

已启动命令耗尽自身时限且整容器清理确认时为 valid fail、runtime_error、tests=not_run；启动/通信/控制等待故障仍 invalid，清理失败阻止评分。边界违规、空回答、Agent 绝对时限、未知用量停止、预算 skip、SDK 漏项对账继续沿用 real-bugs-outcome-time-v1。环境准备及最终组合的有效验证结果可复用，不因收尾习惯重复模型或全量测试。

## 准备、验证与无凭据预览

从仓库根使用既有 SDK Python。准备与验证只下载公开材料/执行本地测试，不初始化模型或读取凭据。已有完整材料不覆写；最终题本已指向独立证据根，不要把旧三题根作为 expanded 的 root。

```powershell
$evalPython='D:/code/nanobot-runs/langfuse-native-20261023/.venv/Scripts/python.exe'
& $evalPython -X utf8 learning/real_bugs.py prepare --taskbook learning/real_bugs_expanded.json --root D:/code/nanobot-runs/expanded-baseline-20261024
& $evalPython -X utf8 learning/real_bugs.py validate --taskbook learning/real_bugs_expanded.json --root D:/code/nanobot-runs/expanded-baseline-20261024
& $evalPython -X utf8 learning/real_bugs_eval.py plan --taskbook learning/real_bugs_expanded.json --split holdout --n-per-task 3 --max-output-tokens-per-request 4096
```

首次准备8个镜像时按题本中 environment_recipe 对应的专用目录构建到其 image 标签；每个目录含 Dockerfile 和 requirements-resolved.txt。批量准备者的原始候选导出、冻结和三容器并发验收脚本留在证据根，最终同一 grader 的并发命令为 `python -X utf8 D:/code/nanobot-runs/expanded-baseline-20261024/validate_candidates.py --frozen`。已有最终证据无需重验；上述 validate 是将来确需重新准备时的可运行入口。

plan 分支只读取题本并计算配置，不访问凭据、平台、provider 或 SDK 客户端，也不要求任务树已经准备。输出 split、全部 task IDs、每题次数、计划 trial 数、实际 cap 与待授权总 token/费用/时长。无预算时明确输出 null、authorization_granted=false。`--task` 可重复，与 split 取交集；跨 split 或未知 ID 会拒绝。保留集3次预览为50题/150 trial/4096 cap，不会生成模型成绩。

扩展题本缺省每请求输出 cap=4096，也可显式传 `--max-output-tokens-per-request 4096`；实际 configuration 记录 cap、题本、split、逐题环境和预算。旧入口未指定 cap 时仍按原算法推导：600000总 token、150 trial、40轮为97；三 trial 时为4096。总 token/费用仍在 trial 间停止，在途 trial 可超门槛；Agent 使用绝对时限，unknown/非 reported 用量停止后续。cap 是生成上限，费用为估算，均不构成供应商硬账单封顶。

本机 scripted SDK 接缝只选新增开发任务Cookiecutter-2（因上述真实环境修复共两次尝试，最终完整通过），执行真实容器 read/edit/公开测试、清理、独立 grader；合成响应不计真实模型能力。具体 task、工具输出、清理、平台读回与 SDK 对账见证据根 REPORT.md。未在保留集上运行 scripted Agent 或调模型。

## 2026-10-24：无进展重复调用提醒阶段1

按固定方案新增学习层 `no_progress_reminder-v1`：CLI 变体默认 A，显式 `--variant B` 才挂载每 trial 独立 hook。B 只在相邻三次均为单一成功 exec、完整参数（排序对象键后）和完整结果完全相同时，通过既有 `run_streamed(..., hooks=...)` 与 `after_iteration` 追加一次固定英文 user 提醒；中断动作、失败或多工具迭代清空状态。hook 使用 `reraise=True` 并记录 SDK 接入，B 接入或回调失败会使 trial 明确无效。未改 `nanobot/`、provider、生产默认策略、题本、grader、参考补丁或镜像。

阶段1实际回放20题A原始完整工具结果：Scrapy-3 首次提醒位置为 iteration 34、连续重复调用7次；Luigi-5 为 iteration 9、连续重复调用32次；其余18道成功题均未触发；总连续重复调用39次，与独立复审的两段长度一致。此离线回放仅验证检测时点，不能证明提醒改变模型轨迹或修复结果。针对性 hook 与配对统计测试为8 passed。

实际 scripted SDK 接缝各跑A、B一次，使用Cookiecutter-2已有task-docker-v2环境、本机SSE和现有Langfuse Experiment；两次均有3次成功exec、4个合成模型请求、工具消息ID和完整回复配对一致、容器清理及平台readback/SDK对账通过。A提醒数为0；B在iteration 2对前三个call ID追加恰好1条提醒，下一次请求读回全部原结果且提醒位于工具回复之后。该场景未修改候选，故独立grader记录 valid/fail；它不作为模型修复效果证据。所有真实 DeepSeek 请求为0，未运行真实模型连通性探针。

代码、逐条轨迹回放及 A/B scripted 证据见 [阶段1报告](D:/code/nanobot-runs/no-progress-reminder-20261024/REPORT.md)。截至该轮，20 题 B 与 50 题保留集 A/B 均未启动。原先拟定的阶段预算、门槛及未执行命令已删除，不作为当前待办。

## 2026-10-24：复审后预算与离线回放修正

复审后`_RealBudget`以累计总token、输入/输出分列峰值费率估算费用、Agent时限三条独立阈值控制下一trial；trial用量先累计，达到或超过任一阈值即不启动后续trial。未知、estimated与mixed usage继续在当前trial后停止，已启动失败/invalid的已知费用仍累计；费用是估算停止阈值，在途trial可能超出，不代表供应商账单硬封顶。此次不改价格。

纯函数`_real_budget_configuration`供plan与实际运行共用。缺省每请求输出cap仍从`min(total_tokens, floor(cost_limit / output_peak_rate))`分配并按计划trial数及41个调用槽推导，显式4096仍保持4096；`effective_token_ceiling`现在是实际token停止上限，`cap_allocation_token_ceiling`只记录缺省cap分配依据。stage2的4,000,000 token/2 USD plan实际总token停止值为4,000,000，cap分配量为1,666,666；stage3的20,000,000 token/8 USD plan实际停止值为20,000,000，cap分配量为6,666,666。

离线`analyze_observations`在相邻观测iteration不连续时清空previous、连续数与tool-call ID；0/2/3同一exec时不触发且重复数为1，添加iteration 4后首触发为4，与线上hook经过空工具iteration 1后再处理2/3/4一致。按修正后的函数重算原20题A：Scrapy-3 iteration 34/7次、Luigi-5 iteration 9/32次、总重复39，其他18道成功题不触发；历史A原始数据不变。

复审后针对性验证为35 passed；原20题A reported usage顺序回放在4,000,000 tokens/2 USD下可启动全部20题，最终2,563,462 tokens与0.8081805 USD估算费用。阶段1 scripted SDK接缝与平台readback未受代码改动影响，复用其既有有效证据；新核对记录见[D:/code/nanobot-runs/no-progress-reminder-20261024/followup-fixes/verification.json](D:/code/nanobot-runs/no-progress-reminder-20261024/followup-fixes/verification.json)。更新后的阶段2及阶段3plan仍是`authorization_granted=false`；新增预算获明确授权后先运行20题B并记录全部推进门槛，再按门槛结果决定是否运行50题holdout配对A/B，不连续无条件执行两条命令。
