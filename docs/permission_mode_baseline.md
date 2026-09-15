# Permission Mode 基线

## 目标

KamaClaude 的权限界面只有两档：

- `ASK`：安全读取按现有默认策略自动执行；策略结果为 `ASK` 的工具调用等待用户选择“允许本次 / 拒绝本次”。
- `FULL_ACCESS`：普通 `ASK` 直接执行，不创建审批 Future，也不发布 `permission.requested`。

两档都受基线危险命令和显式 `deny_patterns` 约束。Full Access 不是关闭安全边界。

## 作用域与生命周期

`PermissionManager` 是 Core 级协调器，但模式状态按 session 保存：

```text
_default_mode = ASK
_session_modes: dict[str, PermissionMode]
```

新 session 默认 `ASK`。`permission.mode.set` 只改变指定 session 的后续工具调用；已有
`PendingPermission`、Future、运行阶段和已执行调用不受影响。TUI 断线重连或恢复同一 session
通过 `permission.mode.get` 从 Core 重新读取模式。Core 重启会重新创建 manager，因此所有 session
回到 `ASK`；运行恢复仍由既有四态 Recovery 负责。

Full Access 不写入磁盘，也不从 `policy.toml` 读取旧的 always 规则。旧配置中的
`permission.mode = "auto"` 仍可读取，并在配置层规范化为 `full_access` 同时输出弃用告警；Core
不会把这个持久配置当作新 session 的运行模式，切换 Full Access 必须由当前用户通过 TUI/IPC 显式完成。

## 决策优先级

```text
baseline deny
  → custom deny_patterns
  → FULL_ACCESS: ALLOW
  → ASK: workspace outside → ASK → allow_patterns → tool default
```

`policy.evaluate()` 是纯静态入口，只返回 `ALLOW`、`DENY` 或 `ASK`。只有
`PermissionManager.check_and_wait()` 处理 `ASK` 时才创建 Future 并发布
`permission.requested`。

## IPC

新增两个不经过普通 Agent 消息的命令：

```json
{"type":"permission.mode.get","session_id":"sess-..."}
{"type":"permission.mode.set","session_id":"sess-...","mode":"full_access"}
```

响应统一包含 `session_id` 和规范化后的 `mode`。`permission.respond` 只接受：

```text
allow_once
deny_once
```

## TUI

- `/mode`：显示当前模式。
- `/mode ask`：切到询问模式。
- `/mode full`、`/mode full-access`、`/mode full_access`：切到完全访问。
- `F2`：在两档之间切换。
- 顶部状态栏持续显示 `ASK · 询问模式` 或 `FULL ACCESS · 完全访问`。

审批卡只显示“允许本次”和“拒绝本次”。Tab 保持 Textual 默认焦点导航语义。

## 关键装配位置

| 层 | 位置 | 职责 |
|---|---|---|
| 策略 | `src/kama_claude/core/permissions/policy.py` | `PermissionMode`、基线拒绝与 `evaluate()` |
| 管理 | `src/kama_claude/core/permissions/manager.py` | session 模式、pending Future、审批恢复 |
| IPC | `src/kama_claude/core/app.py` | 注册 `permission.mode.get/set` 与原有 pending/respond |
| 协议 | `src/kama_claude/core/bus/commands.py` | 权限模式命令/响应模型 |
| TUI | `src/kama_claude/tui/app.py` | `/mode`、F2、模式徽标、两项审批卡 |

运行恢复状态 `WAITING_PERMISSION`、`APPROVED`、`EXECUTING`、`RESULT_SAVED` 未改变。
