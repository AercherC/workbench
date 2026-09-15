# Real-Task Hardening 基线审计

本文件记录本轮 hardening 修改前的实际代码位置和已验证状态。它只描述当前
责任边界，不引入新的 Agent 框架、权限模式或持久化机制。

## 关键路径

- AgentLoop max-step 逻辑：`src/kama_claude/core/loop.py` 的 `run()`，当前在
  `context.step >= context.max_steps` 时直接标记 `exceeded_max_steps`，没有剩余
  步数提示，也没有最后一轮无工具调用约束。
- PlanManager store path：`src/kama_claude/core/runner.py` 的
  `run_and_capture()` 和恢复路径都使用 `run_path / ".tasks"`，因此同一 session
  的不同 run 不共享 active plan。
- Tool invocation 顺序：`src/kama_claude/core/tools/invocation.py` 先做工具存在性和
  schema 校验，随后直接进入 `PermissionManager.check_and_wait()`，工具自身的执行
  前置条件目前仍在 `invoke()` 内部检查。
- Edit read-before-edit：`src/kama_claude/core/tools/builtin/edit.py` 的
  `EditTool.invoke()`，`FileStateRegistry` 的 `NEVER_READ` / `STALE` 检查发生在
  权限审批之后。
- PermissionMode evaluate：`src/kama_claude/core/permissions/policy.py` 的
  `evaluate()`；当前 Full Access 在基线 deny 和 custom deny 后立即返回 ALLOW，
  bash 的 workspace 外命令检查位于其后。
- ActionSemantics failure 分类：`src/kama_claude/core/actions/tracker.py` 的
  `on_tool_finished()` 将所有错误（包括 `permission_denied`）计入 strict failure
  streak、signature 和 total failures；`src/kama_claude/core/events/observer.py`
  的 `_on_failure()` 也把权限拒绝放进 recovery pending failures。
- Final-answer / end ritual：`src/kama_claude/core/loop.py` 的 end-turn 分支负责
  写入 `context.result`；当前只有 verify-before-end 和可选 session-end ritual，
  没有本 run 的最终事实清单注入。

## 基线检查

工作树在审计时已有用户改动，本轮保留这些改动。仓库未安装 `uv`，因此使用仓库
自带 `.venv` 执行等价检查：

- `python -m pytest tests/ -q`：383 passed
- `python -m pytest tests/integration/test_runtime_recovery_e2e.py -q`：4 passed
- `python -m ruff check src tests scripts`：passed
- `python -m mypy src`：passed
- `python scripts/gen_protocol_doc.py --check`：passed
- `git diff --check`：passed

