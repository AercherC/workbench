# Continuum：当前范围与实现状态

更新日期：2026-11-18。本页记录仓库任务与 [并行候选集成](#并行候选集成) 的当前用法。[BASELINE.md](BASELINE.md) 保存历史结果和证据。用户后续指令优先于本文。历史记录中的“下一步”、命令、预算和阶段门槛不构成当前任务。

## 当前范围

**不做 Docker。** 仓库任务与 Continuum 不再推进 Docker 接入、容器恢复、镜像准备、Engine 排障或真实容器验收，也不再把这些项目列为交付通过条件。此前“复用已有 Docker 并补真实验收”的路线已取消。历史文件提到 Docker、机器后来可启动 Docker、代码仍引用 Docker，都不能重新启用这条路线。

产品默认使用 `nanobot/tasks/local.py`，复用原生文件工具、ToolRegistry、ExecSessionManager 和 Shell 进程树回收。这是明确的“单用户、可信本地项目”模式：固定验证命令会在本机执行项目及候选代码，不提供进程隔离、禁网或不可信仓库安全。文件范围是工具入口约束，批准只控制交付写回，均不能限制测试代码本身的权限。现有 `environment.py` 与 worker 仅服务历史题本调用方，产品 Host 不再导入或创建容器。

保留的目标是项目与会话绑定、任务状态、未知结果阻断、候选冻结、独立验证、预览与显式批准，以及通过现有 WebUI 使用同一后端。审批交付是独立业务合同，不与某一种执行后端捆绑。模型、文档、工具输出和记忆只能提供资料，不能授予项目权限或批准交付。

Langfuse 用于在线分析工具调用成功率和失败原因。本地只保留 Session、任务状态、冻结候选、批准和最小结果；不增加多份 prompt/工具正文日志或逐轮报告。不新增沙盒框架、Redis、Multi-Agent、完整客户端或通用事件溯源系统。项目记忆继续使用已有 SQLite + FTS5 实现，检索改进及新模型评测按实际任务另定，不恢复旧题量和阶段门槛。

## 当前结论与验收边界

| 项目 | 已有结论 | 尚未证明的范围 |
| --- | --- | --- |
| 未知结果恢复 | 编辑回包丢失及命令超时后阻断后续工具，Host 保存 interrupted，再次 run 被拒绝 | 不承诺任意断电恢复或未知副作用自动对账 |
| 工具指标分类 | 普通非零退出属于 failure，策略/参数拒绝属于 denied，丢失回包属于 unknown；正文关键词不决定权限分类 | 已在现有修复用例读回工具、验证和交付三类 score；生产流量覆盖率未测 |
| 冻结与审批 | 合成环境下独立验证、冻结候选、目标冲突拒绝、跨会话拒绝及重复应用合同通过 | 本轮使用合成真实 Git 项目，不代表模型在任意真实项目上的修复能力 |
| 单任务入口 | WebUI 认证与命令路由测试、安装包独立安装及 Gateway HTTP 检查通过 | 2026-11-02 的单任务流程未完成真实浏览器验收 |
| 并行集成入口 | 本地 Gateway 与 Chrome 使用脚本化 Provider 完成批准、冲突拦截、修订、复验和重新批准 | 真实模型修订效果与性能收益未测量，见 [2026-11-14 验收记录](BASELINE.md#并行候选集成验证2026-11-14) |
| 项目记忆 | M1 离线实现及来源、审核、同步、隔离合同已有证据 | M1 完整 WebUI 产品化和新的模型收益未证明 |

2026-11-03 审查修复的任务与 WebUI 入口定向组合为 20 passed、1 skipped，覆盖验证命令修改候选或测试、删除配置、将候选替换为目录后退出零的拒绝，以及中文空格路径的完整交付和正常缓存输出。独立验证超时与清理异常保持 interrupted、passed=false。当时的解释器缺少可选 Langfuse SDK；本次平台补验见[评测总结](EVALUATION.md)。详见 [本轮证据](BASELINE.md#验证材料与中文路径审查修复2026-11-03)。

2026-11-02 的受影响调用方 333 passed、1 skipped、最终任务文件 10 passed、1 skipped，以及仓库外 wheel 独立安装、两进程 Session 恢复与交付结果保留原证据身份，未覆盖此次发现的两个缺口。本轮未改文件工具、命令会话、SDK 或客户端协议，复用其未受影响的合同；没有重新构建 wheel，旧安装结果不证明本轮补丁已打包。Gateway HTTP 检查仅证明旧安装后启动和静态入口，不算浏览器验收。详细历史证据见 [BASELINE](BASELINE.md#可信本地项目闭环2026-11-02)。

历史修复开发结果 18/20、N1 4/8 与 N2 7/8，以及单作业 Dream 的 11640 reported tokens 均保留原身份。这些不是此次修复的收益；N1/N2 是非盲、设置存在差异的开发观察，不能作为因果或泛化结论。

## 公开基准与实测指标

[Workbench 评测总结与简历说明](EVALUATION.md) 汇总公开基准、客服 A/B、各项基线差值、Langfuse 实际回读与可引用的简历表述。[历史基线](BASELINE.md) 保留各次运行的条件和证据。

## 实现位置与职责

| 位置 | 当前职责 |
| --- | --- |
| `nanobot/tasks/host.py` | 项目/会话归属、任务状态、冻结候选、独立验证、预览和批准应用 |
| `nanobot/tasks/integration.py`、`integration_repair.py` | 并行候选的组合验证、审批与 Git 引用推进，以及接口冲突后的受限修订 |
| `nanobot/tasks/interfaces.py`、`candidate_git.py` | Python 接口冲突分析和固定 Git 对象读写 |
| `nanobot/tasks/local.py`、`results.py` | 本地文件范围、候选提交工具、固定验证动作、独立命令会话与结构化结果 |
| `nanobot/tasks/environment.py`、`task_env_worker.py` | 历史题本的容器工具；产品默认路径不使用 |
| `nanobot/tasks/observation.py` | 工具逻辑调用分母、五类结果、有限字段投影、可选 Langfuse 出口 |
| `nanobot/command/builtin.py`、`nanobot/webui/inbound_commands.py` | `/task` 命令和经认证用户入口；客户端不拥有执行与批准状态 |
| `project_memory.py`、`project_memory_runtime.py`、`memory_extraction.py` | M1 来源、版本、审核、检索与持久同步 |
| `event_count.py` | M1 显式活动计数，按可信事件身份生成计数和来源清单 |
| `task_resume.py`、`continuum_host.py` | 既有合成恢复与交付实验，保留其调用方和复现用途，不作为新的实施路线 |
| `task_environment.py` | 旧实验兼容导出，复用 `nanobot.tasks.environment`；重复的旧 worker 副本已删除 |
| `real_bugs_eval.py`、`langfuse_eval.py`、`langfuse_platform.py` 及题本 | 既有修复评测、grader 和平台证据的复现入口，有调用方，保留历史用途 |

## 单任务执行

同一实例按 Git 工作树对单任务 Host 加锁。一个项目等待模型或运行验证期间，另一棵工作树可以创建和执行任务。同一工作树的注册、执行和批准仍互斥，状态预览只读。手动执行和自主修复在启动时直接装配文件工具及任务提示，前者提供固定验证命令，后者提供提交候选入口。文件操作、固定验证和候选提交共用运行状态检查。编辑已执行但回包丢失时，同批提交即被拒绝，Host 记录中断。

Host 持有最小规格：可信 Git 项目与当前 HEAD、单个允许修改文件、目标、固定验证 argv。规格在创建时随任务冻结，重新注册只影响新任务。注册要求干净的已跟踪工作树和现存普通文件；`ls-files -z` 按 NUL 分隔 UTF-8 路径，与源码投影的 `ls-tree -rz` 一致，不依赖 `core.quotePath`，中文与空格路径可注册，未跟踪文件仍拒绝。副本仅投影已跟踪普通源码，跳过链接、子模块和既有敏感路径过滤项。依赖与验证可执行程序由操作员预先准备；不自动安装依赖。旧无本地规格的任务保留 SQLite、Session 与候选数据，但明确拒绝继续或批准，不静默切换语义。

操作员在运行 Gateway 的同一 Python 环境注册，例如 `python -m nanobot.tasks.host D:/projects/demo --home D:/nanobot-instance --edit-path src/calc.py --goal "Fix addition" --verify D:/venvs/demo/Scripts/python.exe -m pytest -q -p no:cacheprovider`；`--verify` 必须放最后，后续均为固定 argv，命令以任务副本根为 cwd，不经过 Shell。`--home` 与 Gateway 一致，不传则使用默认实例。验证环境仅继承 PATH、Windows 进程必需项、临时目录与语言设置，不继承任意凭据变量。

在 WebUI 的普通会话里选中已注册项目，用自然语言要求执行与注册目标匹配的修复，例如「请修复加法逻辑并验证结果」。Agent 根据当前请求和注册目标选择调用 `run_repository_task`，Gateway 核对项目、会话和目标后创建任务。同一请求重复调用只返回已有任务状态。默认最多三个修复片段、每段最多 12 次迭代，执行与验证共享 300 秒时限。Agent 自己选择何时调用内部提交工具。Host 独立验收，已知的非零退出会把长度受限的诊断直接返回当前 Agent 循环。候选与上次失败时相同则复用失败证据，Agent 仍可在剩余预算内换方法。工具返回任务 ID、验证结果和停止原因，`/task status <id>` 可查看冻结候选的 diff。验证诊断只传给当前任务的模型上下文，不进入任务结果或观测事件。独立验证通过即交付候选，用户可用现有 `/task approve <id> <delivery_id>` 写回原项目。

手动路径使用 `/task create` 和 `/task run <id>`，一次执行结束为 paused，可以回到同一聊天显式续跑。`/task status <id>` 查看状态，`/task verify <id>` 冻结候选并独立验证。`/stop` 取消、未知副作用和执行中断均阻断自动续修。手动模式提供 `read_file`、`list_dir`、`write_file`、`edit_file` 和无参数的 `verify`；自主模式以 `submit_candidate` 代替 `verify`。模型可直接选择整文件写入或局部替换，二者均受任务可写路径约束。四工具对照的结果见[编辑工具评测](BASELINE.md#受限仓库任务的编辑工具对照2026-11-18)。任务的项目与会话归属由 Gateway 校验。

任务状态、Session 与长期项目记忆各自拥有数据；Langfuse 不参与权限或恢复判断。仅已知可继续的状态允许显式运行，未知结果不得由模型正常终答覆盖。验证前保存 initial 中受保护文件的可信字节，加上冻结候选作为预期输入；验证进程结束、环境成功清理后再次核对验证副本中的这些文件，普通文件类型、解析后路径及字节必须一致。修改、删除或替换为目录/链接时保存 verification_failed、passed=false、validation_materials_changed，拒绝批准；不将副本中的修改升级为候选。新增缓存、报告等输出不参与目录全等比较。退出零且材料一致才可 verified；超时、取消、丢回包或清理异常继续优先 interrupted，passed=false。已知验证失败可显式 run 修正后重新 verify；批准仍只应用冻结字节并检查目标基线，原项目在批准前不变。前后比较不检测命令中途修改后还原，不提供可信本机进程的隔离。

## 并行候选集成

同一可信 Python 仓库的两个独立 worktree 可以分别提交候选。集成 Host 使用独立 `refs/continuum/integration` 作为目标，原工作树和主分支由使用者管理。操作员先用 `python -m nanobot.tasks.integration <仓库路径> register --protect verify.py HEAD <Python解释器绝对路径> -B verify.py` 固定基线和验证命令。`--protect` 可以重复指定受保护的测试文件或目录，放在基线参数前。默认使用默认 nanobot 实例；Gateway 使用自定义配置时，在子命令前添加 `--state <配置文件所在目录>/task-host/integration`。

在选中该仓库的持久 WebUI 会话使用 `/task integrate prepare <分支或提交>`，取得候选结果和相对集成基线的 diff。`/task integrate status <交付ID>` 查看结果，`/task integrate approve <交付ID>` 由原会话显式批准。接口冲突会带出定义、签名与消费方位置；若冲突来自当前候选的调用，`/task integrate repair <交付ID>` 让受限 Agent 修订冲突文件，重新在原验证基线上独立测试，再返回新交付 ID。基线前移时，重新提交候选以获得新的验证和审批。CLI 提供同名的 `prepare`、`status`、`approve` 操作，使用独立的操作员身份。

集成检测聚焦能静态解析的 Python 模块级函数与直接导入调用。检测结果只代表已覆盖的调用；组合测试验证实际交付快照。`python -m nanobot.tasks.integration <仓库路径> compare <候选A> <候选B>` 在同一组合树上输出静态发现和独立测试结果，用于对照；该操作不推进集成引用。Git 需要支持 `merge-tree --write-tree`。测试命令以当前用户权限执行，使用可信仓库和受信任的候选。

## 观测与记录

工具成功率的分母是 Runner 接受的逻辑调用，包含注册表拒绝；同轮同 ID 去重，SDK/网络重试不增加分母，零调用为 N/A。success、failure、denied、cancelled、unknown 分开；工具执行、候选验证、批准应用使用不同指标和分母。

复用 Provider 已有 generation instrumentation，不重复 trace 或累计 tokens；任务出口只保留必要身份、有限状态/原因、数值和模型名。产品使用可选 `nanobot-ai[langfuse]` 及显式 LANGFUSE_BASE_URL、LANGFUSE_PUBLIC_KEY、LANGFUSE_SECRET_KEY 配置，不自动读取旧服务目录或使用默认云出口。SDK 接收仅表示 queued_unconfirmed，平台故障不触发业务重试，平台读回缺失不能说成已上报。

历史 Langfuse 实验命令包含平台可用性前置条件，保留该实验口径；它们的配置加载、服务启动和旧预算不因此成为当前授权。没有现成可用配置时保留观测缺口，不为补指标恢复已取消的 Docker 工作。

## 文档与验证规则

只维护本页的当前设计和 BASELINE 的已执行结果。新增决策直接替换冲突段落，不在文末再叠加一套“当前计划”；BASELINE 不再写未来待办或可滚动使用的授权。旧路线图、交接提示和重复评测计划已删除；[参考归档](archive/pre-continuum-20261025/README.md) 仅保留历史证据与源码阅读材料，不作为执行入口。

验证按本次修改及受影响调用方选择，复用仍有效的结果。本轮产品执行适配不改原生 Runner、文件工具或命令会话实现，验证范围选择任务、文件工具、命令超时/启动/会话隔离、停止命令、WebUI 合同及 WebSocket 入口；未重复全量离线或真实模型评测。已有来源、事务、幂等与批准约束继续保留，不因“简化”删除必要数据正确性。模型评测使用当前任务明确的模型和预算，旧额度、旧命令及旧日志均不自动授权新调用。

## M1 已实现的离线闭环

实现集中在 [project_memory.py](project_memory.py)、[project_memory_runtime.py](project_memory_runtime.py)、[memory_eval.py](memory_eval.py) 和 [test_project_memory.py](test_project_memory.py)。审查修复为 SDK `SessionSnapshot` 补充只读 generation 字段及序列化；没有修改 AgentLoop／Runner、原始修复题本、Docker、grader 或依赖。固定上游基点仍为 `130f4edefebdd6e0191fd9f97da930169912dce5`。

**所有权与接入。** Host 调用 `MemoryDB.register(root)` 创建／找回项目身份，`bind(session, project)` 固定会话；模型请求只能引用已绑定会话，未知身份和跨项目重绑定会拒绝。`root` 是 Host 分配的独立项目运行目录，不能复用旧共享 workspace 或将未审核的旧 transcript 导入新绑定。每项目用原有公开 `AgentLoop(...)` 构造器创建实例并交给 `Nanobot`，SessionManager 存储位于记忆库旁的项目专属目录，保持在 workspace 外。记忆扩展通过 `bot.runtime.add_context_provider()` 和 `on_session_turn_persisted()` 接入；同步从公开 `sessions.get()` 快照读取新增的原生 generation，不替换 `_loop` 内部字段。适配器创建并拥有 Nanobot；`close()` 在取消／等待消费者后卸载回调，并始终 await `bot.aclose()`，消费者已失败时也完成收尾再传播异常。

**全部上下文来源。** 单纯追加 ContextProvider 无法移除 `ContextBuilder` 的原生 MEMORY.md、SOUL.md／USER.md、项目 AGENTS.md、skills、旧会话及摘要，因此本原型采用独立 Runtime workspace 与 SessionManager；这些材料与会话回放随项目隔离，保留原生恢复。工具的 SessionManager 也归对应项目，文件工具开启原生 workspace 限制。SQLite 承担跨项目获准偏好的唯一共享入口，不往共享 MEMORY.md 写项目事实。测试在另一个旧共享 workspace、项目 B 的 MEMORY.md 和旧历史放入可区分文字，检查真实 provider 请求：A 不含这些文字，B 不含 A 事实；A 新会话和重开实例能读取 A 来源。此证据覆盖当前合成 Host 入口，不代表任意旧共享 workspace 已完成迁移，也不宣称进程级多租户隔离。

**版本与依据。** SQLite 保存项目、固定绑定、原始来源、记忆、待办与代际内消息游标，FTS5 保存事实文本索引。Runtime 来源为 `session/generation/消息序号`，同时保留角色、原始文本、观察时间和生效时间；同一原生代际内采用追加合同，支持 `/new` 更换代际后继续使用同项目会话。旧库和固定题本的无代际来源保留 `session/消息序号` 身份，升级来源唯一约束为 session／generation／位置，不改原有来源 ID、记忆外键或 FTS 行号。`/new` 清空会话历史但不代表撤销已审核项目记忆；旧记忆保留，新代事实按正常版本／冲突规则进入。任意同代历史重写／跨项目导入不在支持范围。稳定 `fact_key` 将可信版本关联；合格逐字报告可以独立检索。Host 审核后维护 active／conflict／superseded 当前投影。查询同时限制 observed 与 effective，在允许范围内重建当时有效版本，不使用当前 status 排除历史旧版。只有原始用户以 `修订决定：` 明确修订并经可信审核才替代旧版；同一可信键下关系未确认的不同值保持冲突。`允许全局共享：` 且类型为 preference 的原始用户材料才进入 global；工具证据不能批准共享或修订。两个前缀是本离线原型的显式输入合同，不宣称已识别任意自然语言修订或授权。

**检索与预算。** 先按可信项目／获准全局 preference、观察／生效时间及正式修订确定允许返回的版本。FTS5 同时匹配可信正文和普通报告的短引文。同项目、同来源、同引文的报告命中可指向该时点可见的可信版本，取最靠前的 BM25 命中合并后再计条数与预算，旧报告仍排在当前或未决证据之后。继续使用既有 FTS 行，无需迁移或重索引。Host 检索行保留完整原文用于核验。可信版本送模沿用获准的 text、quote 与版本元数据。全局 preference 仅披露获准片段。Runtime 对实际送模 JSON 转义并按转义后的字符数计预算，最多 5 条、3500 字符。累计超限时跳过整条记录，原生 system／历史预算仍由 Runtime 管理。

**中文行为。** 原生 unicode61 能检索题本中独立的“缓存”标点分段，但“审核”无法命中“审核负责人”。因此索引中文单字和相邻双字，多字查询仅用双字，避免“用”等单字把无答案题错误命中“采用”。“谁负责审核”靠“负责／审核”的字面重叠找回负责人；这不证明任意同义改写或无字面重叠的语义检索。没有增加向量、Hybrid 或手写同义词映射。

**同步与重启。** 短回调仅把会话键写入 SQLite 待办并唤醒异步消费者；`start()` 启动后台消费，抽取失败保留待办、游标与错误；截断及无效响应暂停，已知暂时故障最多自动重试两次，分别在失败后约 2 秒和 4 秒到期。暂停、截止时间和重试次数属于绑定代际的当前游标，同代追加和重启都保留它们。后台只读取暂停或未到期待办的持久会话代际，完整快照确认换代后才解除暂停或退避。会话读取遇到操作队列背压时保留待办、已提交游标和现有抽取排期，下一轮继续检查。可信原生代际变化时，游标归零和清除旧失败状态同事务提交，新代使用独立额度。每条证据成功推进游标时也在该事务清除其退避状态。可信 Host 修正抽取配置或故障后可显式调用 `sync()` 重试，使用 `sync(retry_failed=False)` 可按后台排期消费。启动扫描同时比较原生 generation 和代际内消息游标：generation 变化即登记，即使新历史与旧历史等长。已绑定原生代际发生变化时归零游标，以新的来源身份写入；legacy 首次接入必须先核验旧来源位置连续、数量等于 cursor、角色／原文／观察时间与持久会话的已消费前缀一致，确认后仅补代际元数据，保留 cursor、旧来源 ID 和外键。缺少前缀、时间或任一不匹配均保留待办、游标和原证据，在 errors 中明确标记 legacy sync paused，不盲目按 /new 重放；需可信 Host 另行核对原会话，当前没有绕过审核的强制重放入口。每条消息的来源、候选、报告及游标在同一事务提交；审核另用事务原子生效。同一代际相同来源重复消费不重复事实。消费期间若原生 generation 或消息长度变化，或完成检查时收到同会话保存通知，保留待办供下一轮消费。旧抽取在途时到达的新代消息仍可继续处理，已提交的旧代来源和批准保持可检索。缺少可信代际的旧暂停记录沿用原来的显式恢复入口。测试既覆盖原有保存后通知前中断，也覆盖 `/new` 后新消息保存、通知缺失、关闭重开与补扫。其保证是当前已保存且可读取的代际能够补同步；若未经同步的旧代历史先被 `/new` 删除，不保证恢复已删除原文，也不把原生默认非 fsync 保存说成断电绝不丢失。

**抽取边界。** [memory_extraction.py](memory_extraction.py) 的 `ProviderExtractor(provider)` 使用已有 `LLMProvider.chat()`、固定提示与严格 JSON 结构。抽取的 `reasoning_effort` 和 `max_tokens` 独立设置，默认分别为 `"none"`（显式关闭支持该开关的 Provider 推理）和 1500；公开评测入口对应 `--extraction-reasoning-effort` 与 `--extraction-max-tokens`。既有离线闭环使用 scripted provider，不加载真实凭据或请求 endpoint，当前入口另有显式真实 Provider 注入路径。`ProjectRuntime(..., extractor=ProviderExtractor(...))` 在后台消费已保存原始 user／tool；SDK 的公开快照去除旧 Runtime 注入，assistant、原生摘要检查点及命令不送抽取。首版每次只送当前消息前 6000 字符、Host 来源 ID／角色／观察时间，不提供跨轮上下文；没有补足前缀以外信息的保证，指代、改写和关系判断留待人工核对。完整 raw 留在可信来源表；共享送模仍仅取获准 text／quote 等投影。旧 `Extractor(role, raw)` callable 只供已有人工固定候选/oracle 开发实验使用，仍有显式可信自动批准，禁止把模型接到该接口。task_state、verified_experience 未纳入普通记忆。

## 结构化候选与可信审核合同

模型只返回 `kind/text/key_proposal/quote/source/effective/revision/shared`：类型限 fact、decision、preference；时间为带时区 ISO 或 null，null 采用观察时间。project/session/generation/来源 ID 的权威值来自 Host 当前快照，响应额外路由字段、来源不一致、引用不存在、非法字段类型／事实类型／时间均持久拒绝。`key_proposal` 只保存在候选载荷，不进入可信 fact_key。候选表 `proposals` 与来源、消费游标一起提交，状态为 pending／rejected／approved；合格逐字报告单独进入 memories／FTS。JSON 语法错误、顶层结构错误、工具调用或截断响应属于抽取异常，保留 jobs 和游标并暴露 errors 后重试；结构内非法候选记拒绝理由并继续消费，避免永久重试已拒绝的模型提议。一次响应最多 20 个候选，输出 cap 1500 tokens。

可信 Python 审核接口为 `Review(db).list()` 与 `Review(db).decide(id, approve=..., fact_key=...)`，没有注册成模型工具。批准必须由 Host 选择事实键，重新核验来源；text 与 quote 不完全相同需要 `semantic_confirmed=True` 明确人工确认，非观察时间的生效时间主张也需该确认。字串包含只证明引用存在，不能证明任意改写或时间主张成立。普通事实在同键下保持 active／conflict，只有显式用户 `修订决定：` 且 `allow_revision=True` 才替代旧版；全局共享同时要求用户 `允许全局共享：`、preference 和 `allow_shared=True`。缺乏授权的提议留待审，不能通过模型布尔值获得权限。拒绝调用 `decide(id, approve=False)`；已决定候选不能重复审批或变更决定，不会因同步重启重新生成。批准和版本投影、FTS、审核时间在同一事务提交。

正常 M1 同步默认发布同项目普通报告。候选须通过结构化校验，来自原始用户消息，类型为 fact，text 与 quote 逐字一致，effective 为 null，且未要求共享、原文也无显式修订或共享前缀。普通报告用 Host 的观察时刻，按来源和引文去重。模型误标 revision 不影响符合条件的原话发布。规则明确拒绝 `SYNTHETIC_SECRET` 和常见 `api_key/password/密码/密钥` 的字面赋值格式，凭据检查仅覆盖这些模式。

普通报告的短引文用于索引。送模的 `ordinary_report.user_message` 取同项目、在查询时点可见的完整单条用户原文，附观察时间和来源。整条原文命中既有凭据模式时省略该条。单条超出预算时只提供 `source_locator`，供 Host 按来源 ID 核验，或在有会话读取能力时按会话键和观察时间查找。会话回查受原有权限、保留历史和读取上限约束。定位字段只提供查找坐标。拒绝候选提议只处理该提议的可信身份与权限，合格的普通来源证据独立处理。对应可信版本尚未生效时仍可检索普通报告。对应版本已被正式修订且无可见匹配版本时，旧报告及其索引入口一同失效。历史时点约束本轮 M1 投影。需要隔离先前轮次时，使用新绑定问答会话，避免原生会话回放带入此前上下文。公开及控制评测显式使用 `publish_reports=False`，保持只使用人工批准事实的比较口径。既有已消费历史仍按原游标处理。

```python
# Host 持有 db 与已经配置的抽取 provider；此接口不读环境凭据。
extractor = ProviderExtractor(provider)
runtime = ProjectRuntime(db, project, answer_provider, extractor)
await runtime.start()  # 回调只登记工作；后台才调用抽取 provider。
review = Review(db)
for item in review.list():
    # 先核对可信来源；此处的键来自人工，不采用 key_proposal。
    review.decide(item["id"], approve=True, fact_key="host-selected-key")
await runtime.close()
```

参考限于接口职责：[Mem0 当前 memory/main.py](https://github.com/mem0ai/mem0/blob/main/mem0/memory/main.py) 的 V3 先收集已有记忆／最近消息、生成结构化结果再存储，本轮没有照搬旧论文四操作或声称当前 SDK 能自动消除全部冲突；[LangMem 结构化抽取](https://github.com/langchain-ai/langmem/blob/main/src/langmem/knowledge/extraction.py) 与[后台处理](https://github.com/langchain-ai/langmem/blob/main/docs/docs/background_quickstart.md) 仅借鉴候选 schema 与存储、前台与后台的职责划分。未安装其框架或向量后端。nanobot 的[公开 SDK 说明](https://github.com/HKUDS/nanobot/blob/main/docs/python-sdk.md)及[记忆说明](https://github.com/HKUDS/nanobot/blob/main/docs/memory.md)用于对照概念，实际调用以本地固定源码为准，回调 best-effort，SDK 不自动调度 Dream。



## 公开能力题本最小入口（2026-11-03）

`public_eval.py` 是当前六类公开案例适配入口，复用 SDK `sessions.ingest`、真实 AgentLoop、原生 compact/Dream、ProjectRuntime、ProviderExtractor、Review 和 RunLedger；不改产品策略。运行时 `load_cases()` 返回不带 answer/has_answer 的历史与问题，答案单独输出 `grading-only.json`，只供评分。公开 oracle 输入是官方提供的证据会话子集，不是自行截取长历史；此阶段不能称完整长上下文评测或官方榜单成绩。离线脚本只验证通路，不证明压缩、抽取或问答质量及模型收益；已执行结果见 [BASELINE 对应证据](BASELINE.md#公开题本最小链离线演练2026-11-03)。

新批次 `run/prepare` 在批次根目录写入 `grading-only.json`，仅保留实际选入 entries 的记忆案例，按 case ID 去重，A/B 同题共用一项。每项 `id` 对应运行 case ID，`source_question_id` 对应原题 ID，`answer` 为预期答案，`sources` 为答案来源会话 ID；未选调试题及留出题不导出。参考文件位于各题 workspace、Session 和 MemoryDB 之外，不进入 case、batch.entries、run.json、Provider 输入或候选审核导出。工具题使用确定性 `score_tools`，没有自然语言 gold，仅工具批次导出空列表。`resume` 不读取题本或重建、改写参考文件；旧批次缺少参考也不在恢复时补建。评分标签由独立审核者另存，`score` 继续只读现有 results/annotations，不自动消费参考或生成答案。

来源固定为 [LongMemEval cleaned](https://huggingface.co/datasets/xiaowu0162/longmemeval-cleaned/tree/98d7416c24c778c2fee6e6f3006e7a073259d48f) 的 MIT `longmemeval_oracle.json`，以及 [Gorilla](https://github.com/ShishirPatil/gorilla/tree/6ea57973c7a6097fd7c5915698c54c17c5b1b6c8/berkeley-function-call-leaderboard/bfcl_eval/data) 的 Apache-2.0 BFCL_v4 数据；没有将现行 v4 数据冒称原 v3。默认公开下载与原始运行材料均放仓库外，每次显式传入 `--prepare` 都会下载固定版本及许可说明。

| 调试案例 | 原 ID 与输入范围 | 条件及改编 |
| --- | --- | --- |
| 同会话 | e47becba，全部原始 oracle 会话 | 原会话提问，不运行显式维护 |
| 压缩后 | 同一 e47becba，全部原始 oracle 会话 | 每来源会话原生 compact + Dream 后在原会话提问 |
| 跨会话 | 0a995998，全部三会话 | 每来源会话维护，query 是独立空会话，不重放旧历史 |
| 更新 | 6a1eabeb，全部两会话 | 原自然语言更新，保留现有审核与冲突合同，不加修订授权 |
| schema 参数 | simple_python_0，完整问题与函数定义 | BFCL dict 显式映射 JSON Schema object，本地计算器验证面积 25 |
| 多步 | multi_turn_base_0，仅第一轮 | 明确改编成 mkdir/mv 两工具受控内存文件环境；文件内容使用 report，不加载题本中其他服务状态；其余三轮未纳入 |

全部问题保持英语。LME 原角色、原内容和会话 ID 保留，按原会话日期排序；原日期无时区，统一赋 UTC，仅用于顺序/来源，不声称还原当地绝对时间。保留助手历史，不将其伪装成用户；现有 M1 不抽取 assistant，单条抽取只取前 6000 字符，需如实记录为能力限制。问题日期保留在适配记录，尚未进入原生时间推理提示，因此时间推理不是本阶段验收项。

留出选择为 LME `118b2229`、`6d550036`、`6aeb4375`，载入时仅核验其来源会话与调试集无交集，不参与运行或实现调试。工具留出为 `simple_python_1`、`multi_turn_base_1`，本阶段不适配其内容。正式比较前仍需实现对应工具环境，不能将这两个 ID 当作已经可执行的留出测试。

A=原生正常能力，B=A+M1；同 Provider/model、generation、200000 context、四轮回答和四轮 Dream、相同输入、schema 与维护调度，独立 workspace/Session/SQLite。实际 preset 可显式决定 context 和生成设置。结构化抽取独立使用 `--extraction-max-tokens`，兼容默认值 1500；本轮显式设为 4096，记录在逐题 conditions/run config，resume 必须保持一致。失败保留 `extraction_truncated/invalid_json/invalid_schema` 等类别，不跳过消息、不修补截断 JSON。M1 注入的额外上下文及抽取开销单列。没有工具改动对照，所以工具只跑 A，不计入 M1 改善。原生维护采用每来源会话结束的显式调度，这是实验条件，不声称与线上自动触发频率相同。离线压缩脚本仅归档输入。

当前 CLI 明确分为 `run`、`prepare`、`candidates`、`review`、`resume` 和 `score`。旧的无子命令入口、`--review-input` 和执行后 `--annotations` 已移除：审核必须看已落库的具体候选，评分不再重新生成答案。每次执行必须显式 `--cases`；记忆组默认 A/B，工具只跑 A。`--groups A` 可只运行一组。已有数据省略 `--prepare`；显式传入仍会重新下载固定版本。

单题 A/B 离线准备与续行（PowerShell，仓库根目录，输出目录首次必须不存在）：

```powershell
.venv/Scripts/python.exe -m learning.public_eval prepare --data D:/code/nanobot-runs/public-eval-20261103 --output D:/code/nanobot-runs/public-one --cases e47becba:same-session
.venv/Scripts/python.exe -m learning.public_eval candidates --run D:/code/nanobot-runs/public-one/e47becba_same-sessionB --output D:/code/nanobot-runs/candidates.json
# 独立审核者核对 candidates.json 的历史来源，另存 decisions.json 后执行 review；也可保留 pending 直接续行。
.venv/Scripts/python.exe -m learning.public_eval review --run D:/code/nanobot-runs/public-one/e47becba_same-sessionB --decisions D:/code/nanobot-runs/decisions.json
.venv/Scripts/python.exe -m learning.public_eval resume --output D:/code/nanobot-runs/public-one
```

`prepare` 导入原始历史、完成抽取和该条件的维护后关闭实例并停在 awaiting_review，不生成测试答案。每题 `run.json` 仅保存恢复同一案例所需的输入、配置、阶段、审核记录及已有调用用量；原始历史、候选和批准结果仍由 Session/SQLite 持有。`resume` 核对原配置并只执行回答，不重新 ingest、抽取或 Dream；它只接受完成准备的暂停状态。准备失败、进程强杀或回答中断不提供自动恢复/重放，需保留现场另建诊断运行，不能把未确认的调用当作免费重试。已完成题在 CLI resume 中跳过。

候选导出包含 `run_id` 与 `candidates`，每项有 id/source/payload/evidence。它不导出问题或 QA gold。审核文件形状为 `{"run_id":"原运行标识","reviewer":"实际审核者","review_kind":"human 或 model-assisted 或 test-script","cost":null,"decisions":[...]}`。每条 decision 从导出的具体候选复制 id/source/payload，增加 `decision` 对象，例如 `{"approve":true,"fact_key":"审核者选择的事实键"}`；拒绝为 `{"approve":false}`，未列入的保持 pending。同一消息多个提议各有候选 ID、各选事实键。跨运行标识、来源或候选内容不符会拒绝，不能把另一库相同整数 ID 的审核套到这里。`semantic_confirmed/allow_revision/allow_shared` 继续遵循既有 Review.decide 合同；模型事实键提议、QA gold 和未来内容均不能授予权限。多条审核串行生效，后条失败时前条已决定部分保留，重新导出 pending 后再审，不承诺跨候选整批事务。

独立审核必须记录实际参与者及方式；模型辅助审核的 cost 写明审核模型、token/金额，人工审核可写用时。离线 test-script 审核仅证明审核机制，不是人工盲审或真实抽取质量。自然语言更新仍不加修订前缀，不改变冲突/授权合同。未审候选永不进入 M1 注入；原生记忆和同会话历史是另一条正常输入路径，不能将它们带回的事实误算为 M1 检索收益。

单独执行当前多步工具基线：

```powershell
.venv/Scripts/python.exe -m learning.public_eval run --data D:/code/nanobot-runs/public-eval-20261103 --output D:/code/nanobot-runs/public-tool-one --cases multi_turn_base_0:turn0-adapted --groups A
```

真实小批已获用户“用量按需求进行使用，不用问我”的授权，并完成下述固定单题与两工具验收。使用同一命令的 `prepare` 和 `resume` 时，都显式添加 `--provider-config "实际路径" --preset "既有名称" --total-token-budget 本批请求前门槛 --extraction-max-tokens 4096`；被测模型由既有 public-small preset 选择，不取编码窗口模型。配置由原 factory 加载，模型不取编码窗口模型。批次 budget 在 batch.json 固定，resume 不接受更换预算，并从所有题的持久 calls 恢复已发生 reported/estimated/unknown 用量。账本仍是请求前门槛，单次请求可能跨越门槛，不是服务端硬计费上限；未知总额度的 5% 无法换算或保证。缺少 usage 会阻断后续有预算请求。每题 usage 只汇总自己的调用段，含 prepare 和 resume；summary.json 才是批次累计。失败/预算中断也输出已有成本与停止状态，不把前组用量重复算进后组。该文件协议要求单操作员串行运行，不能并发 resume 同一批次。

仅对已存答案评分（不需要题本、Provider 配置、SDK 或网络）：

```powershell
.venv/Scripts/python.exe -m learning.public_eval score --results D:/code/nanobot-runs/public-one/results.json --annotations D:/code/nanobot-runs/annotations.json --output D:/code/nanobot-runs/scores.json
```

每个标注须含 case/group/完整 answer/布尔 correct/非空 basis；绑定错误拒绝，脚本回答和未标注答案不进入真实 QA 分母。输出配对分母、改善、退化、共同失败及百分点差。执行不会自动读 gold 或评分，也不为评分重跑 Agent。`score_answers()` 继续可作为纯函数使用。引用充分性、澄清、无关工具语义评分和完整长历史仍不在本阶段覆盖范围；工具分层分别检查工具阶段注册 schema 送模一致、输出结构、选工具/参数和最终模拟状态；原生工具预算耗尽后的无工具收尾不参与 schema 送达检查，普通工具阶段漏传仍失败。面积题允许省略默认 unit 或显式 units；多步工具将 workspace 内等价绝对/相对路径归一，mv 的 destination 必须为目录。正确操作重试允许，错误源/目标及越界尝试仍判参数语义失败，即使恢复后最终状态成功。每次文件调用在规范化前进入 operations；拒绝项保留 arguments=null 和固定错误类别，不被后续有效操作列表掩盖。结构评分仍使用模型实际调用参数，规范化拒绝不等于 schema 不合法。

归因只在证据支持时赋值：错误参数为 schema/parameters；正确参数而最终状态错误为 execution；其他不足以判断语义因果的错误保留 unknown。逐题保存维护停止信息、审核身份、检索来源、分类用量及 trace/span ID，不建立额外日志平台。旧 2026-11-03 首轮逐题 usage 使用累计账本，不能作为单题成本；批次 summary 总账保留原身份，新入口已修正逐题分段。

Langfuse 用执行命令的显式 `--langfuse` 启用，规范配置为 LANGFUSE_BASE_URL、LANGFUSE_PUBLIC_KEY、LANGFUSE_SECRET_KEY；不要求 LANGFUSE_HOST，不读旧目录或推测目标。按 [SDK 4.7.0 构造器](https://github.com/langfuse/langfuse-python/blob/v4.7.0/langfuse/_client/client.py) 显式传入 base_url/public_key/secret_key，初始化按 public key 共享的资源，供 Provider instrumentation 的 get_client 复用。每个 result.langfuse scope 的 configuration.status 区分 disabled、missing_config、sdk_unavailable、init_error、ready；缺项仅记录 missing_fields 字段名，不保存地址、凭据值或初始化异常正文。关闭时不导入或构造 SDK；失败不改变或重试业务。ready 仅表示构造成功，不是平台接收证明。

每题每次执行阶段建一个 current 父 span，在 scope 生效时从 span.trace_id/id 取得关联；现有 Provider generation instrumentation 继承该上下文，不另建 generation、不累计平台与本地两份 tokens。prepare/resume 各有一个阶段 scope，run_id 关联同一题，结果保留全部 scope。scope.status 成功为 scoped，建 scope 失败为 scope_error；结束后 flush 并用 Observations API v2 按实际 trace ID 查询最近一天数据（最多100条，has_more保留分页未尽状态），仅请求 core/basic/model/usage，读回异常记 readback_error。flush 不是接收证明，只有返回匹配 trace 的非空 observations、readback.platform_received=true 才表示实际读回；HTTP 200空列表不算收件。离线 SDK 替身只验证初始化参数、关联和 GET 参数，不是平台收件证据；真实部署兼容、generation 父子关联及接收读回仍需当前目标验收。参考 [Langfuse trace ID 与上下文](https://langfuse.com/docs/observability/features/trace-ids-and-distributed-tracing)。


### 2026-11-03 修复后真实验收

证据位于 `D:/code/nanobot-runs/public-paired-20261103/`，旧证据保持原身份。固定题 `e47becba:compacted` 保留完整 oracle 会话；A/B 均为 deepseek-flash，context=200000、temperature=0.1、回答 max_tokens=8192、reasoning_effort=null，回答与 Dream 均四轮，同来源和维护调度，独立 workspace/Session/SQLite。旧失败消息由持久同步游标 8 精确定位，正式抽取器 4096 上限诊断输出 2032 tokens、finish_reason=stop，单次用量 2417 tokens。

B 共 13 条候选，经 GPT-6.1 Sol/high 非盲模型辅助审核批准 10 条、拒绝 3 条未解析指代，未授予共享或修订权限；审核聊天成本 unknown/N/A。学历事实与来源 `answer_280352e9/b8a3c55add91407d824b70c814534f66/4` 已在实际送模的有限 M1 投影中确认，见 result.injected_memory_context；不另存完整请求日志。A 答案为 “You graduated with a degree in Business Administration.”；B 答案为 “You graduated with a degree in Business Administration — and you mentioned it's been helpful in your new role.”。答案固定后独立 score：双方正确，paired_denominator=1、改善/退化均 0；单题证明闭环，不能推断统计或泛化收益，原生记忆也足以回答。A Dream 达到 max_iterations，B Dream 完成；上限和调度相同，不将实际维护轨迹差异隐藏。

两个工具案例各仅一次修复后真实运行，schema_delivered/structure/selection_and_arguments/final_state 全通过。旧真实工具调用另存 `old-tool-replay.json`：面积可选 units 在新口径通过，多步旧错误路径轨迹仍判语义失败；其中修复后环境重放为反事实诊断，不覆盖旧运行成绩。

| 范围 | 调用数 | reported tokens | Provider 秒 |
| --- | ---: | ---: | ---: |
| 旧失败证据单条抽取诊断 | 1 | 2417 | 14.887 |
| 正式 A | 7 | 34474 | 22.057 |
| 正式 B | 12 | 40171 | 53.982 |
| 两工具真实小批 | 5 | 6928 | 7.333 |
| 合计 | 25 | 83990 | 98.260 |

A 阶段 answer/compaction/Dream 为 6385/10093/17996 tokens；B 为 6912/10108/13558，另 extraction 9593。批次账与逐题合计一致；全部 usage reported，estimated=0、unknown=0。诊断/工具/记忆门槛分别为 12000/40000/180000，是请求前门槛，非服务端硬上限。金额 N/A，未核实当前实际适用价格；平台用量不与本地重复累加。

本轮实际 SDK 为隔离目录中的 **4.18.0**（此前 4.7.0 说法未代表实际加载版本），服务 health 报告 **4.67.0**。首轮 legacy trace GET 返回404，收尾已确认服务错误正文是 v4 events_only 模式禁用该接口；不能据此断言未入库或 worker/存储损坏。按 [官方 v4 Public API](https://langfuse.com/docs/api-and-data-platform/features/public-api) 改为 api.observations.get_many，限定时间、trace及字段，不叠加旧接口fallback。本机 task observation 在模块导入时提前创建共享 SDK 资源，后传入构造器的 HTTP 客户端不会生效；SDK 查询曾502而同请求显式直连200，现用公开 api setter 为同目标/凭据绑定直连查询客户端。只影响本地观测查询，Provider网络设置不变。

### 2026-11-03 收尾验收

独立证据目录 `D:/code/nanobot-runs/public-closeout-20261103/`。先新增“mkdir ../outside → 正确mkdir → 正确mv”的回归，旧实现误判全对（失败输出 regression-before.txt）；再将 operations 登记移到规范化之前。修复后 schema_delivered=true、structure=true、selection_and_arguments=false、final_state=true、correct=false，failure_stage=schema/parameters。缺源/缺目录等直接早返回均已在登记之后，不新增事件系统。正确绝对/相对路径及正确重试合同继续通过。仅运行 learning/test_public_eval.py：22 passed；未修改其他模块，复用此前不受影响的抽取/runtime验证，没有重跑模型或全量测试。

平台已通过真实收件与 generation 父子关联验收：同一 base/凭据匹配为true，项目为 nanobot-eval（Nanobot Evaluation）。一条明确无模型诊断 span 的 OTLP POST200返回队列对象JSON，没有 partial_success/rejected_spans 字段，因此不将字段缺失默认记成零拒收；该span已从 v2 API按同一trace读回。复用旧面积真实trace 66ec81132140ece29c265cab9207f95b，读回两条GENERATION，parentObservationId均为af6d9be7d4e6a609、model均为deepseek-flash；逐调用 total/output/input/cache_read 经平台非缓存/非推理分量还原后与本地一致，总2569 tokens。见 platform-v2-fixed-readback.json，平台与本地不重复累计。此结果纠正首轮“尚未读回”的状态，不覆盖旧平台诊断文件。宿主3000端口归属Docker backend，仅查询宿主进程，未运行Docker命令或进入容器；无需服务运维即可完成本次修复。

本次收尾新增 Provider 调用0、tokens0、付费模型调用金额0；仅一条无模型诊断span，聊天执行/审核成本unknown/N/A。原A/B双方正确、paired_denominator=1、改善0及25调用83990 reported tokens保持不变，本轮没有新增记忆收益证据。


### 2026-11-03 固定两题价值诊断协议

本批固定 `e831120c:cross-session` 与 `6a1eabeb:update`，使用原 LME_REV 的完整 oracle 会话，保留 assistant 和来源日期；这是已知参考的开发集、非盲模型辅助诊断，不能外推完整长历史或榜单收益。旧争议计数题不运行。运行只接受历史、问题和日期；grading-only.json 保存参考、rubric 及所需事实的消息锚点，不供执行或审核消费。电影题接受 3.5 周或明确 2+1.5 周，两处 MCU 描述是替代支持而非第三事件；更新题必须明确最新已报告 PB 为 25:50，27:12 可作为旧值，泛泛冲突不能判对；QA 答对与数据库 supersede 分开记录。

采用 2026-11-03 阅读的 main 源码职责划分：[Mem0](https://github.com/mem0ai/mem0/blob/main/mem0/memory/main.py) 的来源写入与读取分离（当前 V3 为 additive 路径，不声称此处自动 ADD/UPDATE/DELETE）；[LangMem](https://github.com/langchain-ai/langmem/blob/main/src/langmem/knowledge/extraction.py) 的候选、稳定事实身份与持久化分离；[Graphiti](https://github.com/getzep/graphiti/blob/main/graphiti_core/utils/maintenance/edge_operations.py) 的来源/观察时间/有效版本区分；[LongMemEval](https://github.com/xiaowu0162/LongMemEval/blob/main/src/evaluation/evaluate_qa.py) 的检索与 QA 分评。main 可变，这不是固定发布版说明。本批不引入这些框架、向量/图后端、自动自然语言修订或新审核层。

两题各 A/B 独立 workspace/Session/SQLite，A 原生能力、B 叠加 M1，同 deepseek-flash、temperature=0.1、回答8192、context200000、reasoning_effort=null，回答/Dream各四轮，抽取4096；每来源会话结束 compact+Dream，空 query 会话回答。候选全部由 GPT-6.1 Sol/high 按原历史审核，成本 unknown/N/A，缺少授权的 revision 不批准、不修改提议；新旧 PB 同可信事实键。检索仍3500字符/最多5条。按实际注入投影判事实送达，不能以库存在或 source 命中代替。

本批原始证据目录 `D:/code/nanobot-runs/public-value-20261103/`。两题历史共 54,435 字符，四个组各两次维护；参考前轮单会话 A/B 总 74645 tokens，加本轮更多历史与抽取，固定批次请求前 token 门槛 360000（允许一次请求跨越，非服务端硬限）；未知 usage 停止后续预算请求，不自动重试业务。总账分 answer/extraction/compaction/Dream，保留 reported/estimated/unknown，审核聊天 unknown，金额 N/A；Dream轨迹差异不解释为稳定因果成本。失败按实际抽取、审核政策、检索、注入或生成证据归因；不跑分后改算法、换题或加题追分。

复现：通过现有 `prepare --data D:/code/nanobot-runs/public-eval-20261103 --output 新目录 --cases e831120c:cross-session 6a1eabeb:update`，接 `candidates/review/resume/score`；prepare 与 resume 均显式加 `--provider-config D:/code/nanobot-runs/public-real-small-20261103-120438/provider-config.json --preset public-small --total-token-budget 360000 --extraction-max-tokens 4096 --langfuse`。原始环境与隔离 SDK 由证据目录 invoke_eval.py 载入，不输出凭据。


本批已完成：电影A/B均对，更新A错B对；paired=2、improved=1、regressed=0、both_failed=0。73次调用341770 reported tokens，明细、完整答案及证据见 BASELINE 同日“固定两题 M1 价值诊断”与证据目录。所有关键事实实际送达B，更新两值同键仍conflict，未实现自动supersede；电影同值不同引文也被标conflict。观察到的单题改善同时伴随不同原生Dream轨迹，只能作为开发诊断。下一步优先设计同值/更新/冲突及时间的最小合同，与原生维护口径协调；本批不更改政策、不换检索后端、不增题。真实v2延迟读回6条answer generation，parent/model/usage逐条一致。


### 2026-11-03 可信事实值、报告关系与来源时间合同

当前最小合同已实现，替代上一小节“下一步先设计”的建议；旧A/B及其成本保持历史身份。Review.decide 新增可选 `canonical_value: str`、`relation: {kind, target_id}`、`basis: str`。规范值/关系必须显式 `semantic_confirmed=True`；关系须附非空审核依据。规范值应保留实体、属性、数值、单位、约数及事件范围，不能只按相同数字合并。自然语言是否确为同事件、已有事实或目标由可信审核承担；机械校验不宣称理解任意语义。 审核活动事实时，若同一条用户消息明确给出日期、已发生的参与动作和相关限定，可将这些信息一起保留在该事实的规范值里，同时保留原始引文和来源。计划、重复描述及其他消息分别按其来源和语义处理。

关系 kind 为 `same_value`（目标须有相同的已审核规范值）、`later_report`（同一事实的明确后续已实现/当前事实报告）、`unresolved`（审核不能确认不同值的关系）。目标只能是同 project、同 fact_key、已获准的具体 memory ID。later_report 另要求新旧均为fact、规范值不同、新来源 observed 及事实 effective 都晚于目标；不能按审核/入库顺序推断，不把目标、计划或较晚消息回顾较早事件当更新。明确事件时间由既有effective+semantic_confirmed合同确认，没有日期就沿用观察时间，但审核者仍须检查陈述是当前事实。

`_versions` 决定可信版本投影：同规范值的引文作为重复支持，不再误报冲突；未审核规范值的老记录仍按原文保守比较。later_report 使旧支持标 `report_role=previous_report`，当前报告标 `latest_report`，无法消解的不同值保留 `status=conflict/report_role=unresolved`。旧报告仍可检索，当前报告优先使用既有预算；历史查询at先过滤来源/生效时点，再应用可见关系，不泄漏未来报告。保留所有原始来源与引文。没有自动revision、物理删除或持久supersede；原修订前缀、allow_revision及共享权限不变。

数据库只为memories增加 nullable `canonical_value/relation_kind/related_memory_id/review_basis`；老库不回填语义，不变更来源ID、FTS rowid或审核身份。旧调用仍合法，已经获准提议不能重审；新库可复用缓存Provider提议，但须标记“复用而非新抽取”。memory_reference与RuntimeContext携带获准值/关系及新旧角色，新增字段计入原有3500字符检索和实际编码预算；未审提议不可注入。

公开评测审核文件仍绑定run/id/source/payload，`decision`中可传上述字段；实际审核身份、decision和basis保存在run.json。`candidates`现在另导出approved_memories的具体ID、作用域、事实键、引文、来源、时间和规范值，便于先审核基准值，再正常导出ID选择后续关系；不加入QA参考。例：`"decision":{"approve":true,"fact_key":"同一实体属性","canonical_value":"审核确认的值及限定条件","semantic_confirmed":true,"relation":{"kind":"later_report","target_id":实际已批准ID},"basis":"来源为何支持当前事实而非目标"}`。

原生Memory的history.timestamp继续表示归档写入时间；新增source_time仅记录本次新归档来源消息时间范围start/end及unknown数量，不声称覆盖累积摘要的全部历史事件。archive_session直接从捕获的原始source_messages取时间；summarize_transcript/provider compaction在输入缺时间时仅从可信Session唯一准确匹配的非命令/非摘要记录恢复，重复或未匹配来源保持未知，不使用当前时间补全。摘要请求包含范围及按来源顺序的消息日期，history持久保存范围，Dream分别展示Archived at与Source message time。旧history无该字段时显示unknown；原文显式事件日期仍与消息日期分开。既有摘要日期依赖保留的文本，不从新chunk时间倒推。

compact/Dream默认模板统一区分同值支持、明确后续报告、目标与真实歧义，禁止把个案冲突写成SOUL普遍澄清规则。workspace Dream override仍按既定优先级读取，不覆写用户文件；该自定义模板可能需要用户自行采纳新增语义。原始来源、运行时注入排除、原生工具/游标及归档失败行为继续沿用。

采用2026-11-03阅读的可变main源码职责：[Graphiti重复/矛盾区分](https://github.com/getzep/graphiti/blob/main/graphiti_core/prompts/dedupe_edges.py)、[按已确认关系与时间失效](https://github.com/getzep/graphiti/blob/main/graphiti_core/utils/maintenance/edge_operations.py)、[LangMem稳定ID关联](https://github.com/langchain-ai/langmem/blob/main/src/langmem/knowledge/extraction.py)、[Mem0 additive提取与来源约束](https://github.com/mem0ai/mem0/blob/main/mem0/configs/prompts.py)。只借鉴职责分离，不搬模型自主写回、图/向量依赖或CRUD权限。

本轮独立证据 `D:/code/nanobot-runs/fact-contract-20261103/`：离线及最小真实核验已完成；6次调用30962 reported tokens，缓存抽取新增0调用，真实回答与原生维护保留2023日期。不是新的公平A/B，也不改变旧73次调用341770tokens的结果。完整结果与剩余限制见BASELINE同日合同小节。


### 2026-11-03 历史临时状态的原生时间限定

默认compact将“当前工作状态”限定在来源会话时间，每条临时事实前置来源日期/当时语气；Dream只保存有来源时间限定的历史临时状态或省略长期副本，历史仍可访问。无新证据既不能推断仍在进行，也不能推断已结束；新明确确认可支持其报告时点状态。稳定偏好、已完成事件和最新已报告成绩独立保留，目标不是成绩。时间未知仍未知，归档日期不是事件日期；自定义workspace Dream优先级不变，不自动覆写。

独立证据`D:/code/nanobot-runs/temporal-state-20261103-1510/`：定向181 passed；native-only三条重构短来源链、五问已运行一次，32调用179118 reported tokens。目标临时状态在三份摘要/持久文件均保留日期，重开新会话实际送达；但整体语义验收未通过：核心4/5、附加陈述全部有据0/5，两个Dream达上限、一个回答达上限，来源日期误配、相对日期误算及无依据当前否定/过去结果推测仍存在。当前确认与迁移为合成，确认时间戳晚于实际运行，为日期级对照，不能当真实壁钟当前证据；开发者非盲模型辅助评分。不是M1收益或新的A/B，不自动授权追分或扩大后端。逐例结果、原文与预算见BASELINE本轮记录及report.md。


### 2026-11-03 整理逐条来源绑定与Dream起始状态

整理请求现在将每条新来源的role、observed与正文相邻，普通路径只修改精确对齐的历史副本，原生Provider续接或不能精确对齐时追加来源证据块；不改变原Session、服务端既发历史、system/developer或工具协议，不新建持久来源ID。来源证据计入输入估算，超限保持raw fallback；observed是报告时间，相对日期仅绑定本消息，未知及旧checkpoint日期不从新范围补齐。Dream统一附加三个canonical目标文件的stat状态快照，override仍优先；只将FileNotFoundError认作缺失，其他I/O错误传播，工具检查与completed/游标合同不变。

独立证据`D:/code/nanobot-runs/source-binding-20261103-1620/`：定向197 passed；一次真实18调用105608 reported tokens，三例compact核心日期绑定3/3，两次Dream正常completed且cursor0→1→2，重开QA核心2/2。但历史QA max_iterations、确认QA附加“五年多”算术错误，整体仍未通过；摘要/文件另有来源片段下的待办/习惯概括争议。快照未阻止首次缺失读取，本例未重复换路径寻找。不是总体准确率证明、M1收益或公平A/B，不追加付费追分；详见BASELINE及证据report.md。


### 历史取证与工作状态合同

会话搜索是忽略大小写的连续字面子串匹配，空格与词序有意义，不是多词 AND、正则或语义搜索。可访问范围由 SessionType.public_history 统一决定，普通 conversation 可访问其他持久会话的标题及可见 user/assistant 历史（含摘要前），返回最多5会话、各最多2片段；read_session 返回最近最多8条可见或匹配消息，每条正文有界。空查询读取最近消息，空搜索或一次有界读取都不能证明更早从未发生。已知 session_key 时可直接回查；不新增分页、自动改写或检索后端。

memory技能按需区分整理后的USER/MEMORY、history.jsonl归档摘要及已保存Session；使用系统给出的路径和可用会话工具，不猜内部库路径。timestamp是归档时间，source_time是新来源范围，不替代逐条事件日期；原文可能仅是摘录或已不可用，不能承诺恢复。上下文已足够时不强制重复查找。

Dream 维护记录声明独立 `dream` 类型（needs_handle=False、public_history=False），手动及定时入口在首次提示保存前通过共享会话准备入口写入metadata，保留持久审计正文；ephemeral通用语义不变。SessionManager初始化注册类型并用既有事务为 `dream:` 所有者命名空间下无显式类型的旧记录补齐身份，显式conversation或其他类型不覆盖，不删除历史。普通search/read/sidebar共用类型合同，不各自按前缀过滤；内部仍能读取维护审计。默认compact先把显式来源范围/覆盖声明绑定到限定的消息（可跨相邻消息），来源声明本身不是独立用户事件；旧摘录请求和“后续未提供、完成未知”保留在同一事实行，再判断状态。

默认compact保留有证据的工作交接，允许没有待办。完整当前会话的新请求、明确剩余工作或失败可支持pending；实际交付/成功结果保留完成；明确旧摘录缺后续只支持曾请求、完成未知。建议不升级成事实，邻近话题不自动绑定指代。Dream保持该不确定性，不把unknown变成Open asks或把局部请求变成永久偏好。既有来源时间规则与workspace override优先级不变。这些提示规则不构成确定性语义保证；有限真实验收及未证明项见BASELINE。


本合同限定验收证据`D:/code/nanobot-runs/evidence-contract-20261103-1730/`：定向119+28项通过；一次真实16调用97665 reported tokens，完整交付/明确待办摘要正确，两次Dream完成，重开QA核心2/2、执行1/2；摘录摘要仍将缺后续写成当时未产出而停止下游，QA另有派生证据“独立”及有界取证后的过宽否定。正常search/read确实找回另一个来源会话地点；两QA未加载memory技能，技能文本效果未证明。整体仍未通过，不是A/B或泛化准确率，不追加预算，详见BASELINE及report.md。

本轮身份与摘录修复证据 `D:/code/nanobot-runs/dream-identity-20261103/`：受影响组合510 passed、1 skipped，SDK/private subagent补充88 passed，夹具清理后定时入口1 passed；导入边界通过。四组compact中原双消息摘录正确绑定完成未知，完整交付/明确待办保持各自状态；包装对照第二行未独立重复日期。4个逻辑调用30379 reported tokens，第四组一次流停滞后内部自动重试，失败尝试usage未知，实际总量unknown。外层账本未在内部重试前阻断，冻结执行控制未完全满足；发现后停止业务请求，真实产品Dream/重开QA未执行，不得视为本轮通过。四trace有限延迟读回均确认，Scores未上传。非盲模型辅助开发观察，不是泛化保证；实际细节见BASELINE和本轮report。


### 固定公开小样本对照入口（2026-11-03）

`learning.public_compare`复用`public_eval.run_case`、候选审核与RunLedger；A0是独立git archive的130f4edefebdd6e0191fd9f97da930169912dce5，A1为当前原生运行时，B1为同运行时加M1。固定两道LongMemEval oracle与四道BFCL留出题，oracle只有证据会话，不能解释为长历史检索成绩。原始结果保留，评分另存；未完成、未标注不补零，A0→A1和A1→B1分别配对。

本轮材料目录`D:/code/nanobot-runs/public-comparison-20261103`；其中`execute.py`显式加载原已授权`.env`并选择对应源码路径，不输出配置秘密。第三方数据和必要Python AST checker在该目录`third-party`，固定版本与许可证同目录；不安装完整榜单。checker直接加载官方Python函数，仅替换无关模型/Java/JS导入，按OpenAI合同将点号转下划线、dict/float转JSON Schema类型，其他schema内容完整保留。模拟工具只记录调用，因此执行成功率与终态N/A。旧受控执行题仍由`test_public_eval.py`覆盖合法默认参数、不同路径和拒绝后恢复的分维度合同。

下面是本批实际入口。`run`已存在的题目跳过；`resume`只能续行已暂停审核题，不重新生成已完成答案。不要用这些命令为本批追加轮数或预算。A0通过execute.py选择仓库外旧源码，当前产品代码不会复制进旧版。

```powershell
.venv/Scripts/python.exe -m learning.public_compare prepare --root D:/code/nanobot-runs/public-comparison-20261103 --data D:/code/nanobot-runs/public-eval-20261103
.venv/Scripts/python.exe D:/code/nanobot-runs/public-comparison-20261103/execute.py run --root D:/code/nanobot-runs/public-comparison-20261103 --group A0 --config D:/code/nanobot-runs/public-real-small-20261103-120438/provider-config.json
.venv/Scripts/python.exe D:/code/nanobot-runs/public-comparison-20261103/execute.py run --root D:/code/nanobot-runs/public-comparison-20261103 --group A1 --config D:/code/nanobot-runs/public-real-small-20261103-120438/provider-config.json
.venv/Scripts/python.exe D:/code/nanobot-runs/public-comparison-20261103/execute.py run --root D:/code/nanobot-runs/public-comparison-20261103 --group B1 --phase prepare --config D:/code/nanobot-runs/public-real-small-20261103-120438/provider-config.json
.venv/Scripts/python.exe -m learning.public_eval candidates --run D:/code/nanobot-runs/public-comparison-20261103/runs/B1-118b2229_cross-session --output D:/code/nanobot-runs/public-comparison-20261103/candidates-118b2229.json
.venv/Scripts/python.exe -m learning.public_eval review --run D:/code/nanobot-runs/public-comparison-20261103/runs/B1-118b2229_cross-session --decisions D:/code/nanobot-runs/public-comparison-20261103/review-118b2229.json
.venv/Scripts/python.exe D:/code/nanobot-runs/public-comparison-20261103/execute.py run --root D:/code/nanobot-runs/public-comparison-20261103 --group B1 --phase resume --cases 118b2229:cross-session --config D:/code/nanobot-runs/public-real-small-20261103-120438/provider-config.json
.venv/Scripts/python.exe -m learning.public_compare score --root D:/code/nanobot-runs/public-comparison-20261103 --annotations D:/code/nanobot-runs/public-comparison-20261103/annotations.json
```

QA标注数组每项必须含`run_id/case/group/comparison_group/answer/correct/basis`，完整答案必须完全匹配，并附`judge/blinding/unsupported_extras/disputed`说明；候选审核文件只使用来源和候选，不提供QA参考。官方LongMemEval互操作输出为逐组`question_id+hypothesis` JSONL，不自动调用官方付费judge。400000是本轮执行范围门槛，非用户原始预算或服务端硬限。评测明确禁内部重试，每次请求以输入JSON字符数加最大输出token预留；失败usage未知后不准后续实际请求，恢复仍阻断。生产重试政策不变。答案、抽取、压缩、Dream与judge分别报告用量；人工/模型辅助审核成本缺失记unknown。

本批实际已停止：A0第二题Dream出现未知usage，之后所有真实请求禁止。A1命令仅执行恢复拒绝验证；B1的prepare/candidates/review/resume未执行、相关路径不存在，上面这些B1命令只是正常暂停审核入口用法，不能在该冻结批次执行。报告见`D:/code/nanobot-runs/public-comparison-20261103/report.md`。本批无任何完整配对，不支持版本或M1收益结论。


## M1 显式活动计数

可信 Host 或评测显式调用 `await count_events(provider, question, question_at, candidates)`。调用方从 `MemoryDB.retrieve(..., at=question_at, references=True)` 的同项目、已获准投影中选取候选，用 `EventEvidence.from_reference(event_id, row)` 绑定人工确认的事件身份。同一事件的多份证据可共享身份，同一记录可用 `excerpt` 指定不同事件各自对应的原文片段。事实键只用于检索和记录。常规问答继续使用 `ProjectRuntime.context`。

Provider 只返回逐候选的纳入、排除或不确定判定。调用方可为支持的 Provider 配置 JSON 对象模式。无效响应、截断或遗漏候选抛出 `EventSelectionError`。结果的 `count` 与 `render()` 共用按事件身份去重的来源集合。计数覆盖已提供的证据，检索上限不能证明历史完整。调用方可单独检查 `decisions` 是否符合原问题语义。

## 公开评分修复（2026-11-03）

运行完成（`N_completed`）仅指原生 `completed` 且无错误；有效回答（`N_answered`）要求实际正常模型正文，空白、运行占位和基础设施诊断不作答案。`max_iterations` 收尾确有正常模型正文时可以独立评核心正确，但不计正常完成。核心正确与标注中的 `unsupported_extras`、运行终态分别解释。`N_plan=14` 为冻结计划，`N_attempt` 按已有实际请求的题次计数，`N_judged` 为可判题次；coverage 为 answered/plan，各组 rate 为 correct/judged，零分母为 null。memory/tools 与 A0/A1/B1 分开列出 planned/attempted/completed/answered/judged；两种配对仅使用两侧均可判的相同题目，不补零。

BFCL 仅评本地 Agent 的首次正常请求响应中的完整调用集合，使用固定官方 AST checker，不代表完整官方榜单复现。首次响应失败、无响应或仅有预算收尾时为 N/A，不能取后续成功响应替换；实际正常零调用可评 irrelevance。同一响应多调用不去重，后续重复/纠正留在 responses、tool_calls 和 response_diagnostics。首轮可判而后续失败时保留首轮分数，运行完成另报。旧 BFCL 仅有扁平 calls 的记录无法可靠重建边界，首次响应为 N/A。模拟工具业务执行和最终环境状态仍为 N/A。

旧冻结批次只读复算命令：`.venv/Scripts/python.exe -m learning.public_compare score --root D:/code/nanobot-runs/public-comparison-20261103 --annotations D:/code/nanobot-runs/public-comparison-20261103/annotations.json --output D:/code/nanobot-runs/public-scoring-fix-20261103`。score 不读取 Provider 配置，不请求模型；新目录保存 scored-results.json 和 metrics.json。旧正常记忆答案仍按完整绑定标注评分。将来若授权真实运行，建议按题交错 A0/A1/B1 优先形成配对；本轮不新建调度器或运行批次。
