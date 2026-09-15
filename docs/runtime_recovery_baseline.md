# Runtime Recovery 基线清单

> 审计日期：2026-09-14  
> 审计范围：`KamaClaude-main` 当前工作树；本清单记录的是 Phase 0 删除前审计，不代表任何机制已经按改造方案移除。

## 仓库状态

- 当前 HEAD：`3cc1fef5f466059be3a277cd9c6fb8d702ae23db`
- 当前分支：`main`
- 当前工作树状态：审计时已有未提交改动，包含 `.env.example`、`WIRE_PROTOCOL.md`、`src/kama_claude/cli/commands/resume.py`、`src/kama_claude/cli/commands/run.py`、`src/kama_claude/core/app.py`、`src/kama_claude/core/bus/commands.py`、`src/kama_claude/core/bus/events.py`、`src/kama_claude/core/config.py`、`src/kama_claude/core/loop.py`、`src/kama_claude/core/permissions/manager.py`、`src/kama_claude/core/permissions/policy.py`、`src/kama_claude/core/permissions/storage.py`、`src/kama_claude/core/resume.py`、`src/kama_claude/core/runner.py`、`src/kama_claude/core/session/manager.py`、`src/kama_claude/core/tools/builtin/bash.py`、`src/kama_claude/core/tools/invocation.py`、`src/kama_claude/core/tools/sandbox.py`、`src/kama_claude/core/tools/workspace.py`、`src/kama_claude/tui/app.py`、`tests/unit/test_permission_sandbox.py`、`tests/unit/test_session_hygiene.py`；另有未跟踪的 `src/kama_claude/core/run_state.py` 和 `tests/unit/test_permission_recovery.py`。这些改动属于审计前工作树，后续改造不得覆盖或回滚。

## 当前实现位置

- `run_state` 实现位置：`src/kama_claude/core/run_state.py`；由 `core/runner.py`、`core/loop.py` 调用，当前保存 `phase` 与 `pending_tool_calls`，尚未使用四态 `ExecutionPhase`。
- permission pending 实现位置：`src/kama_claude/core/permissions/manager.py` 的 `PendingPermission`、内存 pending/history 与恢复逻辑；持久化位于 `src/kama_claude/core/permissions/storage.py`，文件为 sessions 根目录下的 `permission_pending.json`。
- consumed 实现位置：`src/kama_claude/core/permissions/manager.py` 的 `PendingPermission.consumed`、`resume_unconsumed_grants()`、`mark_consumed()`；调用点在 `src/kama_claude/core/tools/invocation.py`。`src/kama_claude/core/subagent/registry.py` 另有用于“完成通知只消费一次”的独立内存集合 `_consumed`，不属于权限请求状态。

## 删除前审计结论

- 旧 resume 是否仍存在：是。`src/kama_claude/core/resume.py` 仍提供 `scan_and_mark_interrupted_runs()`、`find_resumable_run()`、`build_resume_goal()`；`core/app.py` 在 daemon 启动扫描并注册 `agent.resume`，CLI/TUI 仍有对应调用。
- `session.resume` 是否仍存在：是。它由 `core/app.py` 注册，`core/session/manager.py` 与 TUI 重连路径使用；其语义与 `agent.resume` 仍需保持区分。
- checkpoint 是否仍启用：是。`core/checkpoints.py` 提供 `CheckpointCommitter`；`core/runner.py`、`core/loop.py` 通过 `agent.auto_commit_checkpoints` 接入；CLI/TUI 还暴露 `workspace.checkpoints` / `workspace.rewind`，并有集成测试。
- sandbox 是否仍启用：是。`permission.mode` 接受 `sandbox`，`core/app.py` 与 `core/runner.py` 对 WSL2/Docker 载体做启动/装配校验，`core/tools/builtin/bash.py` 在该模式下执行到载体；对应配置与单元测试仍存在。
- Observer 是否有消费者：有真实注册路径。`core/app.py` 启动时订阅 `Observer(self._bus)`；`core/events/observer.py` 产出 `agent.observer`，桌面端 `desktop/src/main/eventAdapter.ts` / `types.ts` 保留适配类型；`tests/unit/test_observer.py` 与 eval 指标测试仍覆盖该旁路。当前未证明它参与 Runtime 决策。
- `session_always` 是否仍存在：是。`PermissionManager._session_always` 仍参与策略判断与响应写入，单元测试仍直接覆盖；`_persistent_always` 从 `policy.toml` 读取并保存。
- client disconnect 行为：`PermissionManager.cancel_session()` 仍存在，当前权限恢复测试覆盖断线/取消路径；是否应删除“断线隐式 deny”需在 Phase 4 结合实际调用链改动。

## 测试位置

- 现有恢复测试位置：`tests/unit/test_resume.py`、`tests/unit/test_permission_recovery.py`、`tests/unit/test_session_hygiene.py`、`tests/integration/test_s4_session_ipc.py`。
- 现有 daemon E2E 测试位置：`tests/conftest.py` 使用 `subprocess.Popen` 启动真实 daemon；`tests/integration/test_s4_session_ipc.py` 使用该 fixture 做 TCP 集成测试。当前未发现覆盖“daemon A 进程终止 → daemon B 重启 → 原 run/tool_use 恢复”的专门 E2E。

## Gate 0 基线结果

- `\.venv\Scripts\python.exe -m pytest tests/`：`385 passed in 44.06s`
- `\.venv\Scripts\ruff.exe check src tests scripts`：PASS
- `\.venv\Scripts\mypy.exe src`：PASS（106 source files）
- `\.venv\Scripts\python.exe scripts/gen_protocol_doc.py --check`：PASS
- `git diff --check`：PASS（仅报告现有文件的 LF/CRLF 转换 warning）

