# 权限模式配置残留审计与后续清理

## 当前结论

运行时权威来源已经是 session 级 IPC/TUI：

- 新 session 默认 `ASK`；模式通过 `permission.mode.set`、TUI `/mode` 或 F2 修改。
- `permission.mode` 配置表项仍被 schema 接受，用于兼容旧配置；Core 会记录
  警告并以 session 默认模式为运行时依据。
- `KAMA_PERMISSION_MODE` 仍保留兼容入口；旧值 `auto` 只归一化为
  `full_access`，不会改变新 session 的默认 Ask。
- 协议文档当前只暴露 `ask` 和 `full_access`，没有旧的 always allow/deny
  状态或持久化权限规则接口。

因此本轮不删除 schema 和环境变量，避免把兼容清理误混入生命周期、Recovery
和 TUI 验收。

## 已发现的残余

`docs/long_task_capability_design.md` 仍包含历史设计语境中的 `auto`、sandbox
及旧配置描述。它不参与运行时配置解析，本轮仅记录，不做大范围文档重写。

## 后续清理建议

在单独的兼容窗口内完成：

1. 停止新文档和示例继续宣传 `permission.mode` 与 `KAMA_PERMISSION_MODE`。
2. 保留一次发布周期的旧值告警和归一化，再移除兼容读取。
3. 清理历史设计文档中的旧权限状态、sandbox 和 auto 表述。
4. 删除 schema 残留前，先补充迁移提示与用户配置升级说明。

