# 环境迁移与清理进度记录（2026-09-13 已续做）

以下保留原暂停记录作为历史快照；当前结论与验证结果见文末“续做结果”。

## 本次会话已完成（全部验证通过）

### 1. trace 子系统拆除 + token 统计（代码已改完，已在本轮提交）
- 删除 `core/trace/`、app/runner/socket_server/ipc_broadcaster/config 全部接线、
  `[trace]` 配置节、`KAMA_TRACE_*`、`kama trace` CLI 命令（CLI 收缩为
  `{ping,run,resume,core,sessions}`）
- eval 的 payload 证据基建迁至 `evals/kama_eval/payload_trace.py`，worker.py 已改
- token 统计：`RunFinishedEvent` 增加四个 token 汇总字段；runner 订阅 llm.usage
  累加（EventBus 新增 unsubscribe）；`kama run` 每步 `[llm] in N (+M cached) / out K`
  + 结束行汇总
- WIRE_PROTOCOL.md 已重新生成并 --check 通过
- 验证：ruff/mypy 0 issue；单测 368 + 集成 7 + eval 自测 336 全绿；
  真跑冒烟（DeepSeek/WSL2 沙箱）success，token 行逐项吻合
- 两份文档：`docs/cleanup_feature_parity.md`（开源对比清理分析）、
  `docs/web_search_capability_design.md`（web 搜索接入设计，推荐 Tavily + SearXNG 备选）
- 旧 trace 历史文件 `~/.kama/traces/daemon.jsonl` 已随目录删除；代码提交 hash 见本记录末尾

### 2. .env 迁移 + C 盘运行态收拢（配置迁移已完成，Tavily key 待用户完成）
- `C:\Users\chchxh\.kama\.env` → `D:\code\kamaclaude\.kama\.env`（原样迁移，未改内容）
- `setx KAMA_ENV_FILE=D:\code\kamaclaude\.kama\.env` 已设置（仅新进程生效）
- 已验证 daemon 能从新路径加载凭据（shell 无 key、旧文件已删，daemon 正常启动过一次）
- `.env` 已追加 TAVILY_API_KEY 占位（注释态）+ SearXNG 备选注释；
  `KAMA_LOG_FILE` 已改为 `D:/code/kamaclaude/.kama/logs/core.log`
- `C:\Users\chchxh\.kama` 已清空并建成 **junction → D:\code\kamaclaude\.kama**
  （PowerShell New-Item -ItemType Junction，免管理员；policy.toml 和 backup/ 已随迁保留，
  logs/、traces/、启动日志已删除）

## 历史暂停点：当时待排查的启动失败

最后一次验证启动（`KAMA_ENV_FILE=... kama core start`，未显式传 KAMA_PORT）报
"failed to start daemon (127.0.0.1:7437)"：
- startup log 只有 2 行 INFO（permission manager mode=ask + sessions root），
  无 traceback、无 listening 行 → 进程在 make_provider 之后、bind 之前消失或卡死
- 正常信号：policy.toml 从 D: junction 读到（persistent=2）、logs/ 已在 D: 创建、
  CLI 端口 7437 与 .env 的 KAMA_PORT=7437 一致
- 疑点（按可能性排序）：
  1. `_wait_until_ready` 10 秒超时太短（首次冷启动 + junction 首次 IO），daemon 实际可能已起
  2. SSL_CERT_FILE / httpx 相关的启动期异常被吞
  3. dotenv 里 KAMA_PORT=7437 与某残留进程端口冲突（已确认无残留进程，可能性低）
- 注意：失败后 pid 文件已被 CLI 清理、无残留 python 进程（已查 28852 不存在）

## 当时的续做入口（已完成核对）

1. 复现：`KAMA_ENV_FILE="D:\code\kamaclaude\.kama\.env" kama core start`（不传 KAMA_PORT），
   若再失败直接看 `D:\code\kamaclaude\.kama\kama-core.startup.log` 全文（勿只看回显的 2000 字符）
2. 若确认是超时误报：手动 `kama ping` 确认 daemon 已在 7437 即可，属 `_STARTUP_TIMEOUT_S=10`
   偏短，可调大或忽略
3. 全部验证通过后，把本次代码改动 git commit（建议拆两个 commit：trace 拆除+token 统计、
   eval payload_trace 迁移）
4. 用户后续动作：注册 https://app.tavily.com 拿 key，去掉 `.env` 里 TAVILY_API_KEY 的注释

## 续做结果（2026-09-13）

### daemon 启动失败核对

- 用显式 `KAMA_ENV_FILE=D:\code\kamaclaude\.kama\.env`、不向命令传 `KAMA_PORT`，前台
  `python -m kama_claude.core` 成功加载 D 盘配置，并在约 2 秒后监听 `127.0.0.1:7437`。
- 同样条件下 `kama core start` 后台启动成功（CLI 总耗时约 8 秒）；完整 startup log 为 4 行：
  permission manager、sessions root、listening、config。
- 随后 `kama ping` 返回 pong、`kama core status` 为 running；只停止本轮启动的 PID，确认
  7437 端口最终无监听进程。
- 结论：记录中的那次“两行 startup log 后失败”本轮无法复现，现有证据不足以把根因归因于
  `_STARTUP_TIMEOUT_S=10`、SSL_CERT_FILE、端口冲突或 provider 初始化，因此没有为猜测修改
  daemon 启动等待逻辑。当前冷启动数据也不支持“10 秒过短”这一判断；保留 startup log 回显
  机制以便下次失败时取得完整证据。

### 清理与审查修复

- trace 子系统继续保持从产品 core 路径移除；KamaEval 的完整 LLM payload 证据由
  `evals/kama_eval/payload_trace.py` 自有，补充 UTF-8 与请求/响应链路测试。
- run token 汇总保持按 `llm.usage` 事件累加，`run.finished` 携带四类汇总；补上共享总线
  unsubscribe 测试，并让 `kama resume` 与 `kama run` 使用同一 `llm.*` 订阅口径。
- 核对并修复 Windows 环境中的独立基线问题：排除 `WindowsApps\bash.exe` 这个 WSL 别名，
  事件文件测试显式 UTF-8，eval milestone 测试不再依赖 Windows 不支持的 POSIX `test -f`。

### 本轮验证

- `ruff check src tests`：通过；改动文件定向 ruff：通过。
- `mypy src`：通过；`scripts/gen_protocol_doc.py --check`：通过。
- `pytest tests/unit -q`：370 passed；`pytest tests/integration -q`：7 passed。
- `pytest evals/tests -q`：337 passed。

### 本轮本地提交（未 push）

- `179d270`：移除 core trace 并补充 run token 统计。
- `1a8b593`：将 eval payload trace 收拢到评测层。
- `4ff9aac`：修正 Windows shell 与跨平台评测基线。
- `bc7cd56`：记录 web 搜索能力接入设计。
- 本迁移记录与本条目一并落盘。

### 仍需用户完成

- Tavily：自行注册 https://app.tavily.com 获取 key，然后只在 D 盘运行时 `.env` 中取消
  `TAVILY_API_KEY` 占位注释并填入真实值；不要把 key 写入仓库、日志或提交记录。
