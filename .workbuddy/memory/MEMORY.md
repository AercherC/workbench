# KamaClaude 项目长期记忆

## 定位与进程模型
从零实现的本地 Claude Code Agent 运行时（mini 版，教学/简历项目）。Python 3.12 + uv + Hatchling。
kama / kama-tui（客户端，独立进程）↕ TCP 127.0.0.1:7437 JSON-RPC 2.0 NDJSON ↔ kama-core（常驻 daemon）。
入口：`kama-core = kama_claude.core.app:run`，等价 `python -m kama_claude.core(.app)`。
目录：core/{bus,transport,runner,loop,context,tools,permissions,session,compact,llm,skills,agents,subagent,mcp,task,trace,events,config,config_loader}；tui/app.py（事件路由中心 `_handle_event_inner`）；cli/。
- 会话 workspace 绑定已全链路贯通（2026-09-10）：客户端 → session.create → runner 用 resolve_workspace 注入文件工具 → SpawnAgentTool 透传。测试 tests/unit/test_workspace_binding.py（16 例）。
- **Planning State（2026-09-11 Phase 2 落地）**：`core/task/plan_model.py` + `plan_manager.py` 单文件 plan.json 原子落盘（坏 JSON→空计划+warning）；状态机 completed 终态；depends_on 永久保留动态算就绪；task_plan 全量替换（version 递增，返工=重规划）；task_create 已删除；system prompt 每步注入 `## Current Plan`（context.plan_renderer 闭包，loop.py 零改动）；事件 plan.*/task.* 在 core/events/plan.py（activity/observer 同款旁路先例）。报告 PHASE2_IMPLEMENTATION_REPORT.md。

## 配置与凭据（铁律）
- `core/config_loader.py` 是**唯一**允许 load_dotenv 的模块（护栏 test_dotenv_loading_is_centralised_in_config_loader，静态扫 src+evals）。凭据在 `~/.kama/.env`（2026-09-10 已迁移，仓库 .env 已删，备份 ~/.kama/backup/）。
- 优先级：进程环境 > KAMA_ENV_FILE > ~/.kama/.env > 源码根 legacy .env。源码根 detect_source_root() 从 __file__ 上溯，禁用 Path.cwd()。workspace 内 .env 永不读取（安全边界）。配置来源必须与 daemon cwd/workspace 无关。
- sessions_dir 默认 `<工作区根>/.kama/sessions`；优先级 KAMA_SESSIONS_DIR > config.toml > 默认。`.kama` 命名重载：~/.kama 是全局配置目录，工作区 .kama/sessions 是会话目录，同名不同义。

## Windows/daemon 关键约束
- 后台派生用 CREATE_NO_WINDOW|DETACHED_PROCESS；fire-and-forget Popen 必须 `_disown()`（置 returncode=0）且在任何 return/exit 前，否则 shutdown 阶段打 WinError 6 句柄无效、被误判启动失败（护栏 test_cli_core_lifecycle）。
- daemon 启动路径禁止删除文件类副作用（沙箱进程级拦截 rmtree 会让 daemon 起不来）。
- 集成测试必须用 tests/conftest.py 的 daemon_sessions_dir 隔离会话目录。
- bash 工具在 Windows 有兼容问题（POSIX `VAR=value` 前缀交给 cmd.exe），未处理。

## 会话卫生
历史判据=内容（store.has_conversation 三元探测）；create 不落盘，close/resume 只在有内容时写盘；CLI：kama sessions list [--all] / prune [--yes]（默认 dry-run）。

## 权限（policy.py 6 层）
deny_patterns → OUTSIDE_CWD → session always → 持久化 always(~/.kama/policy.toml) → allow_patterns → 工具默认（**未登记 DEFAULT_POLICIES 的工具兜底 ASK**）→ 仍 ASK 挂 Future 等 permission.respond（60s 超时）。

## 扩展点
- 新 IPC 命令：bus/commands.py → app.py handler + server.register() → 重生成 WIRE_PROTOCOL.md。
- 新事件惯例（activity/observer 先例）：在 core/events/*.py 定义、**不进 bus Event 联合**（envelope 是 dict 泛型）、只在 app.py 接线、WIRE_PROTOCOL.md 不含。activity 层禁读 reasoning/thinking、刻意不接 runner.py（保 KamaEval 零影响）；Observer 只吃原始事件，改动判定用 _MUTATING_TOOLS={write_file}，bash 写盘不计入（已声明漏报，勿"修回"）。
- 新工具：tools/builtin 子类 → runner._build_registry 注册 → policy.py DEFAULT_POLICIES 登记。
- 新 Skill：core/skills/builtin/*.md；新 Agent 角色：core/agents/builtin/*.toml。

## 质量门禁
`uv run ruff check src tests` / `uv run mypy src`(strict) / `uv run pytest tests`。ruff 实际范围无 scripts/（E902），evals/ 不在门禁。

## KamaEval
evals/kama_eval/：worker 子进程 cwd=隔离 workspace 跑真实 AgentRunner，permission_manager=None，评分全确定性。运行：`PYTHONPATH="src;." .venv/Scripts/python.exe -m evals.kama_eval.cli`。

## 桌面端（Electron，desktop/）
与 Python 仅 TCP 耦合。daemon 解析 resolveDaemonSpawn→autoDetectProjectRoot→.venv/Scripts/python.exe，cwd=仓库根。安装位置 D:\KamaClaude-App（与源码分离）。打包：CSC_IDENTITY_AUTO_DISCOVERY=false npx electron-builder --win（沙箱无符号链接权限，签名必失败故禁用）。Python 改动→重启 daemon 即可；TS/TSX 改动→npm run build（调试 npm run dev）。

## 版本控制
origin = github.com/AercherC/piCode.git。**用户约定：只在用户说「需要推送」时才 push**。提交前扫密钥 + check-ignore。本环境推送用 skill git-push-from-sandbox（/d/Git/cmd/git.exe）。.gitignore 含 .kama/、.env*、.venv/、tmp/、uv.lock 等。

## 已知技术债（截至 2026-09-11）
- compaction.auto_threshold=0 禁用自动压缩；tool_result_limit/keep 未贯通；模型选择未贯通 daemon（SessionSendMessageCommand 无 model 字段）；LlmModelSelectedEvent 只实现 static；sessions_dir 实际落仓库上一级（_WORKSPACE_ROOT_LEVEL=5，历史会话在该处）待确认。
- ✅ task_* 权限与测试债已随 Phase 2 解决（2026-09-11）：task_plan/task_update/task_list/task_get 已登记 ALLOW，test_plan_state.py 24 例。
- 环境恢复经验见 skill restore-damaged-repo。铁律：安装路径与源码分离、重要项目有 git remote、恢复后跑门禁。
