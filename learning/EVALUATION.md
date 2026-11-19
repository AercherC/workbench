# Workbench 评测总结与简历说明

更新日期为 2026-11-18。五个已选公开基准中，Aider Polyglot Python、BFCL v4、LongMemEval-S 有实测结果。另有 LoCoMo 交叉验证和自有客服场景。下表沿用各次运行的模型、样本、分母和预算，本轮仅补验已有仓库任务的 Langfuse 平台链路。

## 与基线相比，哪些设计值得保留

| 场景与比较方向 | 基线 → 对照 | 差值与工程决策 |
| --- | --- | --- |
| Aider Python，34 道官方练习，每题最多两次提交。原五工具 → 四工具局部补丁版 | 首提通过 17/34 → 15/34；最终通过 26/34 → 21/34；平均每成功题 37,000 → 46,904 tokens，含失败题开销 | 四工具版的定义缩短 34.0%，最终通过率下降 14.7 个百分点，每成功题用量上升 26.8%。保留五工具，分别提供整文件写入和局部替换。[完整对照](BASELINE.md#实测与默认工具选择) |
| BFCL v4，Python 单函数、多候选、无关请求各 4 题。历史 Runner → 对照 Runner | 首轮调用正确率 10/12 → 10/12；按可判题为 10/11 → 10/11。两组各有 1 道截断、1 道误调 | 改善 0、退化 0。正常响应的模拟分派都是 9/9，其中一次选错工具也成功分派。[判分记录](BASELINE.md#bfcl-工具调用) |
| LongMemEval-S，关键词子串检索 → SQLite FTS5/BM25。读取 500 题，排除 30 道拒答题，最多五条片段映射到来源会话 | 470 道可答题的来源会话 Recall 61.93% → 72.85%；找齐全部来源 47.87% → 60.43%；nDCG 60.55% → 73.89% | 按未舍入分数，Recall 提高 10.93 个百分点，找齐全部来源提高 12.55 个百分点。结论适用于离线证据检索。[检索结果](BASELINE.md#longmemeval-s-完整历史检索复测2026-11-18) |
| 补充证据 LoCoMo，同样的两套检索实现 | 1,527 道证据题 Recall@5 为 41.06% → 44.77%；另抽 16 道问答的 F1 为 10.13% → 18.16% | 检索提高 3.71 个百分点。16 题问答样本单独报告。[证据与问答指标](BASELINE.md#locomo-证据检索和问答) |
| 自有 Webhook 工单，28 工具 → 6 工具。两组均完成修订、审批和一次模拟写回 | 各发出 7 次模型请求，输入 79,026 → 41,792 tokens；未缓存输入 4,658 → 4,800 | 该场景总输入下降 47.1%，差异主要来自缓存读取。宽场景中六工具组出现过未完成审核，成本结论限于同等交付的单场景。[同等交付 A/B](D:/code/nanobot-runs/support-webhook-clarified-ab-20261116/REPORT.md) · [宽场景结果](D:/code/nanobot-runs/support-toolset-ab-20261116/REPORT.md) |

这些基线各有比较对象。Aider 用 Workbench 已有的本地仓库工具作对照；BFCL 从提交 `130f4edefebdd6e0191fd9f97da930169912dce5` 单独加载历史 Runner；两项记忆评测复用 nanobot 原生会话子串筛选，并由评测脚本选词、排序；客服使用同一工单流程的 28 工具 Gateway 配置。整套未修改上游 nanobot 的端到端成绩在这些实验中没有测量。

LongMemEval-S 的总体结果和题型明细来自同一次离线运行，模型调用为 0。在 470 道可答题中的 72 道知识更新题上，找齐全部来源由 43/72（59.72%）升至 59/72（81.94%），提高 22.22 个百分点。表中 nDCG 是 470 题的排序指标。各项差值先使用原始分数计算，再保留两位小数。[按题型的原始指标](D:/code/nanobot-runs/longmemeval-s-20261118/metrics.json)

Aider 的补测把整文件写入也放回统一编辑入口。因模型服务返回 HTTP 402，第三组有 14 道可评分、2 道因余额不足中断、18 道未启动。三组共同的 14 道上，五工具、仅局部补丁、统一编辑最终分别通过 11、8、8 道。最终产品仅校正工具说明，手动和自主模式的工具定义均比原五工具少 28 个估算 tokens；26/34 归于原五工具实测。本地仓库任务每次向模型注册 `read_file`、`write_file`、`edit_file`、`list_dir`，再依模式注册 `verify` 或 `submit_candidate`，合计五个。普通聊天和客服按各自配置注册工具。[逐题配对与用量](D:/code/nanobot-runs/repo-toolset-comparison-20261118/aider-report.md) · [工具注册入口](../nanobot/tasks/local.py)

BrowseComp 已选定最终短答案正确率，τ²-bench Retail 已选定按每题指定数据库状态、沟通等条件判分的任务成功率。两者均无 Workbench 实测成绩。[BrowseComp](https://openai.com/index/browsecomp/) · [τ²-bench 评分规则](https://github.com/sierra-research/tau2-bench/blob/main/docs/evaluation.md)

## 如何用 Langfuse 做评测

模型回答是否修好代码由独立测试判定。Runner hook 为每次逻辑工具调用记录结果；Host 验证冻结候选，并在用户批准后记录交付。三类动作分别发送 Langfuse observation 和数值 score，用 observation ID 将评分与动作关联。任务 ID 可跨手动修订、验证和审批的多个 trace 串起同一张任务记录。受限任务在出口筛选元数据，保留关联 ID、结果类别和模型用量等字段；手动验证的命令参数也经过筛选。[产品实现](../nanobot/tasks/observation.py)

本轮在本机 Docker 的 Langfuse 4.67.0、Python SDK 4.18.0 上，复用已有脚本化 Provider 的仓库修复用例。第一次模型宣称完成后验证失败，修订后验证通过并获准写回。SDK flush 后通过 Public API 单独读取 observations 及 v3 scores，按本地任务 ID 与 observation ID 对齐。共读回 10 条 observations、6 条评分，SQLite 最终状态为 applied。此次未调用付费模型。[本机任务 trace 示例](http://127.0.0.1:3000/project/nanobot-eval/traces/586abbf0568fbba734aba401d2565dfd) · [完整读回回执](D:/code/nanobot-runs/langfuse-task-readback-20261118/receipt.json)

| 平台指标 | 本次读回 | 解释 |
| --- | --- | --- |
| `tool_execution_success` | 3 条，全部为 1 | 三次模型工具调用都执行成功；第一次候选仍未修好。 |
| `candidate_verified` | 2 条，先 0 后 1 | 固定测试先拒绝原候选，再接受修订版本。 |
| `delivery_applied` | 1 条，为 1 | 用户批准后，Host 应用了已验证候选。 |

查看本机实例时，打开下面各阶段的 trace，选中相应 observation 后看 **Scores**。同一任务 `46b869edb31f4f69a8ea88798e6af309` 的第一轮工具和 Host 独立验证各有自己的 trace。按发生次序为[首轮工具成功](http://127.0.0.1:3000/project/nanobot-eval/traces/83c04e7aeac9d3d538335652ea2fe86a)、[首次候选验证失败](http://127.0.0.1:3000/project/nanobot-eval/traces/9562a69b736b135e0fccb6ad17013386)、[修订轮工具调用](http://127.0.0.1:3000/project/nanobot-eval/traces/586abbf0568fbba734aba401d2565dfd)、[修订后验证通过](http://127.0.0.1:3000/project/nanobot-eval/traces/f9a459ce9d312e4e135f8a155d2d7924)、[批准后写回](http://127.0.0.1:3000/project/nanobot-eval/traces/28a48ad6d5b1f56f9e54b44b65c9711e)。

历史真实模型运行另有一次 3 个 trace、32 条 generation 的平台读回，逐条核对父级、模型和用量，共 179,118 reported tokens。运行汇总和 generation 明细描述同一批调用，用量只累计一次。Aider 的计分依据是官方 unittest，用量来自 Provider 回包；本次 Langfuse 回执来自上面的仓库修复用例。[历史用量核对](BASELINE.md#2026-11-03-历史临时状态时间限定有限原生验收未整体通过)

## 本轮代码回归

安装项目已有的 Langfuse 可选依赖后，3 项指标、脱敏与工具拒绝路径的定向测试全部通过。Windows 工作区全量 pytest 为 10,496 项通过、213 项跳过、69 项失败、10 项报错。失败分布为升级任务 68 项和启动保护 1 项，另外 10 项安装器用例在准备 HTTPS 测试环境时出错。复查升级用例时，服务状态进入 `preparation_failed`，直接调用准备流程的用例定位到 pip 下载依赖 wheel 失败。另两个模块的代表用例分别遇到默认端口占用、OpenSSL 生成测试证书时退出码为 1。其余失败未逐项归因。上述三个模块也由仓库的 Windows 常规 CI 分流；本轮的仓库任务与 Langfuse 路径已通过，全仓仍有未解决项。[CI 配置](../.github/workflows/ci.yml)

## 可直接写进简历

当前已能作为 Agent 应用或 Python 后端岗位的个人项目投递。可信本地仓库的修复、验证、审批和写回有可演示的流程，工具设计有同题对照，Langfuse 有实际评分回执。已完成实验都已记录样本、口径与结果。计划中的两项基准、Aider 第三组的剩余样本、Windows 全仓回归和生产流量验证仍有缺口。投递时明确 nanobot 是上游基础，按本人实际承担的工作选择以下条目。

**Workbench｜基于 nanobot 的代码修复与审批工作台**

技术栈：Python、SQLite、Git、Langfuse（Docker 自托管）

面向本地 Git 仓库的辅助开发场景，由 Agent 生成代码改动，开发者审核后写回。

- **修复工具。** 为整文件写入和局部替换提供独立接口。在 Aider Polyglot Python 基准上，相比统一补丁方案，最终通过率高 **14.7 个百分点**，每完成一道题平均少用 **21.1% tokens**（含失败尝试开销）。
- **验证与交付。** 使用 SQLite 持久化任务状态，冻结待交付版本并独立运行测试。开发者预览差异并批准后才写回，目标文件发生冲突时保留用户改动。
- **可观测性。** 接入自托管 Langfuse，为工具执行、候选验证和审批写回分别评分，按任务 ID 关联各阶段记录。通过 API 回读评分，定位到工具已成功执行但候选未通过测试的环节。

投递检索或记忆工程岗位时，可加入“针对跨会话历史证据查找，实现 SQLite FTS5/BM25 检索。在 LongMemEval-S 的 470 道可答题上，相比关键词基线，来源会话召回率提高 **10.93 个百分点**，完整找齐证据会话的比例提高 **12.55 个百分点**。”

### 写法参考

MIT 职业中心建议用项目背景、个人行动和结果组织经历。工具段落用通过率差与单位成功任务用量说明工程取舍，交付段落说明哪些条件可以阻止写回。[MIT CAPD 简历写作指南](https://capd.mit.edu/resources/resumes-writing-about-your-skills/)

GitHub 上 Jake Gutierrez 的样例把项目名与技术栈放在同一行，项目符号用于展开实现；中文 ResumeSample 则提示写清负责的部分、遇到的难题与前后数据。本项目可在标题注明 nanobot，在正文集中说明新增的审批流程和验证证据。[Jake’s Resume 项目示例](https://github.com/jakegut/resume/blob/master/resume.tex#L166-L188) · [ResumeSample 通用程序员模板](https://github.com/geekcompany/ResumeSample/blob/master/etc.md)

面向 Agent 平台或应用工程岗位，可优先选前两条。已有企业职位把评测、追踪、成本或质量监控列为职责，有的明确列举 Langfuse、LangSmith 或同类工具。面试时可以用“工具成功、候选未通过”的实际 trace 解释为什么需要三个评分分母。[Cobalt 的岗位说明](https://job-boards.greenhouse.io/cobaltio/jobs/8912545002) · [Robots and Pencils 的岗位说明](https://job-boards.greenhouse.io/robotsandpencils/jobs/5469793008)
