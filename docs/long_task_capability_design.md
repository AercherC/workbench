# 长任务落地能力设计（v0）

> 状态：**设计稿**。上游输入：P3 批测数据（toy 任务面能力饱和）、评分口径迁移
> （§9，eval 已可作能力度量底座）、领域定位分析（terminal-native SE agent）。
> 目标读者：下一个实施窗口。目标一句话：**把"人盯着的 2 分钟任务"变成"人可离开的
> 2 小时任务"**——缺的不是 loop 智能，而是四类工程设施。

---

## 0. 设计依据（外部先例，已调研 2026-09）

| 来源 | 核心论点 | 本设计的对应要素 |
|---|---|---|
| Addy Osmani《Long-running Agents》 | 像"长跑服务进程"一样对待 agent：中间态落盘、每 N 个工作单元 checkpoint、可从失败恢复 | D2 恢复、D3 checkpoints |
| coleam00《Long-Running Agents》模式库 | **Context Reset**（每次会话从磁盘重读状态）+ **Handoff Document**（本会话写给下一会话的交接文档） | D2 resume、D4 进度纪律 |
| Anthropic《Effective context engineering》 | 上下文是注意力预算；探索性工作放子代理只回传结论 | D6 子代理隔离 |
| ACE-FCA（HumanLayer） | **频繁主动压缩**优于被动累积；以 git/文件/计划为"实际无损"的压缩锚点 | D3、D4 |
| Claude Code permission modes + sandbox auto-allow | Auto 档降低打断但不保证安全；无人值守的正解是 **OS 级沙箱替代逐条审批** | D1 权限三档 |
| OpenHands 差异化 | sandboxed execution 是平台级护城河 | D1 sandbox 档 |
| Aider | git 原生耦合（auto-commit）是长期生产验证的可靠性来源 | D3 checkpoints |
| Augment Code "session-end spec update" | 会话结束仪式：提交代码、更新计划/状态文件、写下一步 | D2 交接、D4 |

**关键否证**（《Inside the Scaffold》源码分类学 + mini-swe-agent >74%@100 行）：
while-loop scaffold 不是护城河，KamaClaude 的 loop 侧已建成（act/verify、压缩、A2/doom
提醒），本设计**不新增任何 loop 控制机制**，全部投入 loop 外的工程设施。

## 1. 长任务五个失效模式 → 现状与缺口

| # | 失效模式 | 现有资产（已建成） | 缺口 |
|---|---|---|---|
| F1 | 上下文竭尽（步数/轮次超出窗口） | 两段压缩 + 外存取回指针；**计划态每步重渲染进 system prompt（压缩自动幸存）**；session notes 跨 run 持久 | 无长任务纪律约束模型维护计划；无会话结束仪式 |
| F2 | 中断/崩溃后人-task 脱节 | SessionStore 线程持久、TUI 历史回放 | 无一键 resume；run 中断后无 interrupted 标记与交接 |
| F3 | 人不在时权限审批阻塞 | PermissionManager 三级缓存（policy deny / session always / persistent always TOML）+ 超时 | 无 run 级模式开关：ask 超时即挂起长任务；无沙箱边界 |
| F4 | 走错路无法回退 | git 可用（bash 内）；A2/doom 提醒已落地 | 无 checkpoint/rewind；Recovery Controller 仅设计未落地 |
| F5 | 验证滞后与不可见 | A2 终止前提醒；VERIFICATION_HINTS；TUI 渲染 | 验证靠模型自觉跑 pytest；无 edit 后静态诊断；无成本/进度仪表 |

## 2. 设计要素

### D1 无人值守权限三档（最小改动、最高杠杆）

`PermissionManager` 增加 **run 级模式**（经 ExecutionContext 或构造参数传入）：

```
[permission] mode = "ask" | "auto" | "sandbox"   # 默认 ask（现状零差异）
```

- **ask**：现状。交互场景用。
- **auto**：evaluate 命中 ASK 的调用自动放行，**deny 规则仍然生效**（安全网保留）；
  session/persistent always 缓存逻辑不变。用于"人偶尔瞄一眼"的半托管。
- **sandbox**：auto + bash 执行落沙箱。v0 载体按优先级：WSL2 发行版（bash.py 已有
  `_resolve_bash`，WSL 被显式排除——放开并作为 sandbox 载体）→ Docker 容器
  （workspace 挂载）。文件工具仍在宿主进程内跑（workspace 挂载点一致即可）。
- deny 正则/always-deny 在所有档位下都硬生效——这是与"跳过权限"的本质区别
  （Claude Code 文档口径：auto 降低打断但不保证安全，沙箱才替代审批）。

**验收**：`diag_permission` 增补 sandbox 档用例；危险命令（rm -rf、curl|sh）在 auto/sandbox
档必须仍被 deny 规则拦截（护栏测试）。

### D2 会话恢复（context reset + handoff）

- **run 结束仪式**（runner 层，`[agent] session_end_ritual` 默认 on）：
  run 结束时若 thread 内有 dirty workspace，注入一条收尾提示（复用 append_step_note）：
  提交可用产物到 git（若仓库）、把"已完成/下一步"写进 plan（task_update）或 note_save。
  对应 Augment/coleam00 的 session-end ritual；与 A2 提醒同路径、同一 run 一次。
- **一键 resume**（TUI/CLI）：对最后一条 `run.finished(reason=interrupted|cancelled)` 或
  用户主动 `/resume` 的 session，以"重读 plan + notes + thread 尾部"开新 run 继续，
  goal 模板由 harness 生成（不回放整个旧 run）。体现 Context Reset 模式——新 run 从
  磁盘状态重读，不依赖进程内存。
- daemon 崩溃恢复：启动时扫描 runs 目录中无 run.finished 的事件流，标记
  `reason=interrupted`（对账可查），不自动续跑（由人决定）。

### D3 git checkpoints / rewind

- **里程碑自动 commit**（`[agent] auto_commit_checkpoints` 默认 off）：A2 链路上
  "验证通过后"的步骤触发 `git add -A && git commit -m "kama: checkpoint <run_id> <step>"`
  （仅 git 仓库内；无仓库则静默跳过）。长任务由此获得免费回退点。
- **/rewind**（TUI，P2）：列出 checkpoint，`git reset --hard` 回退 + 在 thread 注入
  回退说明。对齐 Claude Code 2.0 checkpoints 语义（仅文件产物，不含 bash 外部副作用——
  该边界 CC 文档同样声明）。

### D4 长任务纪律（提示层，零新机制）

长任务 goal 的系统提示追加一段工作约定（`[agent] long_task_discipline`，goal 长度或
显式 flag 触发）：先 task_plan 拆解 → 每完成一项 task_update → 里程碑 note_save →
遵循 A2 验证要求。PlanManager 状态每步重渲染，压缩后计划不丢——这是现有架构的
免费红利，提示纪律只是让它被真正用起来。

### D5 LSP/静态诊断回填（edit 后即时验证）

edit/write 工具结果追加该文件的 LSP/pyright 诊断（errors only，截断）——把"验证"
从"模型记得跑 pytest"变成保存即知。gap 分析已列为观察项；与 A2 提醒互补：
A2 管"跑没跑验证"，D5 管"写完立刻知道错"。Windows 上 v0 载体：pyright --outputjson
按需起进程（MVP，可选装），不引入常驻 LSP 服务。

### D6 子代理探索隔离

工具描述与长任务纪律引导："大范围检索/读代码定位类工作用 run_in_background 子代理，
只回传结论"。spawn 每 run 限一次的配额**按 diag_swe 数据决定是否放宽**（P2 批测
已有 spawn 上限护栏；放宽的前提是子代理树仍受控）。

## 3. 不做清单（与 Recovery 设计同一纪律）

- ❌ 不做 LLM judge / 自动评分模型（方差与成本，评分口径迁移已论证）
- ❌ 不做 Web/GUI/多模态控制栈（与资产不重合）
- ❌ 不做分布式多 agent 编排（先让单机长任务可靠）
- ❌ 不新增 loop 控制机制（scaffold 已饱和，见 §0 否证）

## 4. 分阶段落地与验收（每步绑 eval，这是对开源竞品的结构优势）

| 阶段 | 内容 | 验收（eval 动作） |
|---|---|---|
| **M1** 无人值守最小集 | D1 ask/auto 两档 + D2 resume + D4 纪律 | 新增 `diag_longhorizon` 套件（3-5 个 30+ 步真实仓库任务，Terminal-Bench 式 outcome-first grader）；auto 档无人干预 pass^k；kill -9 daemon 后 resume 完成率 |
| **M2** 安全网 | D1 sandbox 档（WSL2/Docker）+ D3 checkpoints | 危险命令 deny 护栏测试；人为注入错误路径后 /rewind 恢复实验；`diag_permission` 增补 |
| **M3** 验证加速 | D5 LSP 回填 + D6 子代理隔离 | `diag_swe`（真实 bug 修复）steps/tokens 对照；edit→诊断延迟 < 5s |

`diag_longhorizon` 设计要点（借 Terminal-Bench 口径）：容器化隔离、resolution rate
计分（无部分分）、任务含"监控长进程/多阶段构建/跨文件重构"三类形态、grader 只看
终态（hidden pytest / 文件产物 / 进程产物）。

## 5. 风险与反证

| # | 风险 | 缓解 |
|---|---|---|
| R1 | auto 档放行危险命令 | deny 规则全档硬生效 + sandbox 档才允许真无人值守；auto 档文档声明"信任方向不保证安全"（CC 同款口径） |
| R2 | checkpoint commit 污染用户 git 历史 | 默认 off；commit 隔离到 `kama/checkpoints` 分支或 `--no-verify` 前缀消息可过滤 |
| R3 | 长任务提示纪律被模型忽略 | A2/收尾仪式是运行时兜底（机制不靠提示）；plan 每 step 重渲染保证计划可见性 |
| R4 | resume 后目标漂移（旧上下文误导） | Context Reset：新 run 只带 plan/notes/尾部摘要，不带全量旧消息 |
| R5 | 关闭开关时行为变化污染 baseline | 全部开关默认值 = 现状（mode=ask、ritual off 或 ask 等价、checkpoints off）；逐字节等价测试沿用 Recovery 设计 §6 的方法 |

## 6. 与既有路线的关系

```
[已完成] act/verify 闭环 / 编辑工具链 / 子代理推送 / A2+doom 提醒 / 评分口径迁移
[本文档] 长任务落地能力设计        ← M1 已落地（2026-09-12），数据见 §7
   ↓ M1（无人值守最小集）✅ → M2（安全网）→ M3（验证加速）
   ↓ 全程绑 eval（diag_longhorizon / diag_swe / diag_permission 增补）
[并行] Recovery Controller（A1 阈值等 diag_longhorizon 故障注入数据反哺）
```

## 7. M1 落地数据回填（2026-09-12）

四个任务全部独立提交，提交前全量验证（ruff / mypy strict / 单测+集成 / evals），
行为改动均做真实 LLM 冒烟（deepseek-v4-flash，凭据走 `~/.kama/.env`，未打印）：

| 任务 | 落点 | 冒烟证据 |
|---|---|---|
| M1.1 ask/auto 两档 | manager 构造参数 + `[permission] mode` + `KAMA_PERMISSION_MODE`；deny_patterns/always-deny/DENY 默认全档硬生效；`auto_mode` granted 事件可观测 | auto 档 daemon：绝对路径 bash（ask 档必弹审批）零 requested 直接执行，granted decision=auto_mode |
| M1.2 仪式 + resume | `[agent] session_end_ritual`（默认 off）与 A2 在 end_turn 分支接力；`core/resume.py`（interrupted 启动扫描幂等 + Context Reset 交接文档）；IPC `agent.resume` + `kama resume` CLI + TUI picker `r` 键 | 仪式冒烟 run 10 步收尾（git commit + task_update completed + note_save）；kill -9 daemon → 重启扫描补记 interrupted → `kama resume` 续跑 success |
| M1.3 长任务纪律 | `[agent] long_task_discipline`（默认 off）→ system prompt 追加工作约定，位于计划段之前 | 开纪律后首个工具调用即 task_plan，随后 task_update 跟踪 |
| M1.4 diag_longhorizon | LH01 跨文件重构（dict→Record，磁盘格式/边界输出逐字节不变）+ LH02 四段流水线（终态产物逐字节比对）；event_policy 无人值守不变式 | 见下表 |

**diag_longhorizon ×3 收口批测**（auto+ritual+discipline 全开，pass^k 口径）：

| case | 结果 | steps | tool_calls | elapsed | 备注 |
|---|---|---|---|---|---|
| LH01 | 3/3 pass（pass^3=100%） | 25/48/38 | 45/54/52 | 59/114/100s | 全程无干预 |
| LH02 | 2/3 pass | 48/29/34 | 56/46/46 | 136/76/84s | repeat-0 exceeded_max_steps：产物正确（command 门禁全过）但 48 步预算用尽 |
| 权限 | 6 轮零 permission.requested/denied | — | — | — | 无人值守不变式（event_policy 门禁）全绿 |

观察（供 M2/Recovery 反哺）：
- trace 模式 plan_drift_suspected ×4、unverified_completion ×3——提示纪律部分被忽略
  （R3 风险兑现），验证兜底机制存在；LH02 的 48 步预算是首个"步数预算"类失效样本，
  直接支撑 Recovery A1 阈值与 max_steps 供给策略讨论
- LH02 v1 教训：goal 用双引号 YAML 标量时换行折叠压平 report.md 模板，模型忠实复现
  被隐藏测试判负（false_success 被 command 门禁拦住）——用例含格式模板必须用字面量块（`|`）

**smoke/regression 对照（默认开关零漂移验证，×3 锚点协议）**：smoke **9/9 pass**、
regression **6/6 pass**——与 4c25a90 批测锚点完全对齐，M1 全部开关默认值下既有指标零漂移。
过程记录：首批 ×1 曾出现 E04 单次 file_state 失败（agent 自称 success 的 false_success
被门禁拦住），×3 复跑 E04 3/3 确认为 LLM 方差而非漂移；中途 ×3 一度被 deepseek
402 Insufficient Balance 阻断，余额补足后完成（2026-09-13）。

## 8. M2 落地数据回填（2026-09-13）

| 任务 | 落点 | 冒烟证据 |
|---|---|---|
| M2.1 sandbox 档 | `core/tools/sandbox.py` 载体抽象（WSL2 优先/Docker 兜底）；BashTool 经 `wsl.exe --cd <workspace>` / docker 卷挂载落隔离环境，描述动态声明执行落点；决策面与 auto 完全一致、deny 全档硬生效；启动期+装配期双 fail-fast | 无载体机器上 sandbox daemon 拒绝启动并给出 `wsl --install` 指引（真实 fail-fast 冒烟）；实施中真实踩中并修正一个陷阱：wsl.exe 常驻 System32（未装 WSL 也有 stub，`--status` 退出码 50），PATH 探测必然误判可用，必须真实跑进程探测 |
| M2.2 git checkpoints | `core/checkpoints.py`（commit/list/rewind + Committer 协作者）；AgentLoop 在写后验证通过步骤触发 `kama: checkpoint <run_id> <step>`；非仓库/干净树/git 失败一律静默跳过 | 临时 git workspace 冒烟：验证步骤后自动产生 `kama: checkpoint <run_id> 3` 提交 |
| M2.3 /rewind | IPC `workspace.checkpoints`/`workspace.rewind` + TUI ctrl+r 选择器；rewind 只接受 checkpoint 白名单内的 sha；成功后向 thread 注入 `[kama rewind]` 说明 | **恢复实验通过**：真实任务产生 checkpoint → 人为注入错误路径（add 变减法）→ IPC rewind → 文件恢复、thread 说明就位、任意 sha 被拒 |

修复的伴生 bug：SessionManager.create 只存内存不写 meta.json，`_session_workspace`
按磁盘读会 miss 并回落 daemon cwd（真实实验中因 daemon cwd 恰好等于目标仓库而
被掩盖，集成测试暴露）——新增 `SessionManager.workspace_path()`（内存优先、磁盘兜底）。

**M2 收口批测（全部默认开关，验证 M2 开关零漂移）**：diag_longhorizon ×1 = 2/2 pass
（LH01 25 步 / LH02 29 步）；smoke ×3 = 9/9；regression ×3 = 6/6（E04 连续 3/3，
进一步确认前述单次失败为方差）。

**M2 遗留（等环境）**：本机无 WSL2/Docker——sandbox 真跑冒烟与 `diag_permission`
sandbox 档用例待载体安装后补齐；M3（D5 LSP 诊断回填 + D6 子代理描述工程）不受影响。

### 8.1 M2 遗留推进：载体调研与安装（2026-09-13）

**业界沙箱架构三系调研**（OpenHands 文档/issues、Codex CLI 沙箱分析、Claude Code
sandboxing 文档）：

| 路线 | 代表 | 机制 | 隔离强度 |
|---|---|---|---|
| VM/容器系 | OpenHands（全 runtime 进 Docker 容器 + workspace 卷挂载）、SWE-bench | 独立内核/namespace | 最强 |
| 内核沙箱系 | Codex CLI（macOS Seatbelt / Linux Landlock+seccomp / Windows 原生沙箱）、Claude Code（bubblewrap/Seatbelt，读全盘+写限工作区+网络域名代理白名单） | 宿主进程内核强制访问控制 | 中 |
| 无隔离 | OpenHands CLI LocalWorkspace | 直接宿主执行（= 我们的 ask/auto 档） | 无 |

**Windows 选型结论（已拍板）**：Landlock/bubblewrap 在 Windows 不可用；Docker Desktop
本身依赖 WSL2 后端——**WSL2 是 Windows 上 agent 沙箱的地基**（无论直用还是给 Docker
用），M2.1 的载体选型经调研确认正确。隔离强度排序 VM ≥ 容器 > 内核沙箱 > 无。
决策语义对齐：我们 sandbox 档"限制相同、区别只在是否自动批准"与 CC sandbox 两模式
一致；CC 的"读全盘、写限工作区"口径是未来细化方向。

**三个问题的业界实践映射**：

1. 子代理结果同步：CC 前台阻塞/后台完成通知——与我们的 task-notification 注入同构
   （v1.234 对齐已在 M1 前落地）；失败作为信息回报（非结果文本）+ 部分工作保留。
   Anthropic 多智能体工程文的增量建议：子代理应把**完整输出写文件、只传轻量引用**
   回主进程，防多级转述的保真损失（"game of telephone"）——直接支持我们 note_save/
   文件交接路线，M3 D6 描述工程可把此写进 spawn_agent 用法指引。CC 已支持 Ctrl+B
   把运行中任务转后台 + agent_id 恢复续聊，我们 v0 无取消/续聊——列为 M3+ 候选。
2. 任务分派不合理：Anthropic 的委派提示四要素（目标/输出格式/工具指引/任务边界，
   模糊指令导致重复工作）+ 按复杂度的规模律（简单 1、比较 2-4、复杂 10+ 子代理）+
   防滥用护栏；主要纠错手段=父进程重派（lead creates replacement subagents）。
   印证 M3 D6（把"何时派/怎么派"写进工具描述）与我们的配额=1（比业界更保守，
   放宽与否由 diag_swe 数据决定）。
3. 沙箱-宿主同步：业界（OpenHands #9029 workspace 挂载 bug）证实卷挂载路径同样有
   边角案例；我们"同一物理目录"模式无同步层，残余风险=跨 OS 元数据 Quirk（9P mtime
   精度等），与 FileStateRegistry 指纹过期强制重读机制互补（bash/沙箱副作用不更新
   指纹 → edit 强制重读确认，已实现）。

**WSL2 安装进展**（本机实测）：当前 shell 非管理员 → winget/MSIX 直装被拒；
UAC 提权脚本安装成功（`wsl --version`/`--status` exit 0，DISM 启用 VMP 功能）；
`HypervisorPresent=True` 证明 BIOS 虚拟化已开无需动。**重启后已全部闭环（2026-09-13）**：
VMP 激活（WSL 2.7.14 / 内核 6.18）；Store/CDN 发行版下载两次 0x80072efe 断连 →
改用官方 cloud-images rootfs + `wsl --import KamaUbuntu`（导入发行版默认 root、
免交互）；`wsl --set-default KamaUbuntu`。

**sandbox 真跑冒烟（全部通过）**：mode=sandbox daemon 正常启动（fail-fast 探测过真实
载体）；真实 LLM 任务 bash 落 WSL2 Linux（uname=Linux / Ubuntu 24.04）、绝对路径
命令零审批自动放行（4× permission.granted auto_mode，零 requested）、**沙箱内 bash
写的文件宿主侧立即可见**（同一物理目录无同步层）。
**新增 diag_sandbox 套件（SB01）**：M2.1 验收用例——outcome 锚定宿主侧可读的
evidence.txt（跨边界可见性的确定性证据）+ 无人值守不变式（禁 permission.requested
+ ≥1 granted）；须在 KAMA_PERMISSION_MODE=sandbox 批次运行（worker 在 auto/sandbox
档挂真实 manager，ask 档默认路径零差异）。真实批测通过（score 90）。
**探测深化**：`_wsl_available` 三层——wsl.exe PATH → `--status` → `--exec true`
（可选 `-d <distro>` 与执行路径一致）；堵住"包已装但 VMP 未激活窗口期 --status 也
exit 0"的误判窗口，并正确拒绝不存在的发行版（真机三态验证：默认 True / 指定
KamaUbuntu True / 不存在 False）。

### 8.2 权限模式对照与基线安全边界（2026-09-13，对齐调研）

**主流 agent 的模式结构**（CC permissions 文档、Codex approvals/security 文档）：

| 项目 | 模式 | 谁来选 |
|---|---|---|
| Claude Code | default(逐次审批) / acceptEdits / **plan(只读)** / auto(分类器后台安检) / dontAsk(自动拒) / bypassPermissions(文档明示"只在容器/VM 等隔离环境用") | 用户 settings.defaultMode；**模型不能自切** |
| Codex CLI | 沙箱 read-only / workspace-write / danger-full-access × 审批 untrusted / on-request / on-failure / never | 用户 config；**模型不能自切**（越界走 escalation 请求审批） |
| KamaClaude | ask / auto / sandbox（deny 全档硬生效） | 用户 config/env；模型不能自切 |

**模型角色的定位（设计决策，回答"沙箱是否由 LLM 决定"）**：两家一致——**沙箱是用户
设定的策略包络，模型在包络内工作、不能自选隔离级别**。安全依据：会话内容可被注入
（LLM 不能给自己松绑）；危险时刻恰是模型"决定不用沙箱"的时刻。模型的正确角色是
**知情与适应**：工具描述声明执行落点（已实现），命令失败时换路（模型自适应）。CC 的
增量体验：沙箱内命令免审批（包络内的流畅性）+ 越界时请求审批升级（escalation）；
前者我们已有（sandbox 档 ASK 自动放行），后者 v0 不需要（工作区共享，越界需求少），
列为未来项。plan/只读档是两家共有的第三种形态，列为 M3+ 候选（依赖语义层 READ 画像，
已有基础）。

**完全访问模式（auto 档=宿主直跑）的安全边界——基线危险命令黑名单**：
发现真实缺口——auto 档下 DEFAULT_POLICIES 的 bash deny_patterns 为空，无人值守时
模型可执行任意未审批命令且无兜底黑名单。对齐 CC "显式 deny 永远生效（deny-first，
连 hook 的 allow 都不能覆盖）"：新增 `BASELINE_DENY_PATTERNS`（policy.py Tier 0，
全档硬生效、自定义策略/always-allow 缓存/auto|sandbox 档均不可绕过），只收系统级
破坏形态：rm 递归强删 ~/$HOME//（含通配尾）、curl|wget 管道进 shell、mkfs、dd 直写
块设备、fork bomb、关机重启。~/subdir 与 /tmp/x 等工作区外普通路径不拦（交给
outside-cwd 闸门）。实现教训："-rf" 是单个 flag token，lookahead 必须匹配
`-[a-z]*r`/`-[a-z]*f` 而非独立 `-f` token（首版正则漏配所有 rm 形态，正负样本
矩阵验证后修复）。
