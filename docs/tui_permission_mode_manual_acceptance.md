# TUI 权限模式人工验收

## 环境

使用真实 Core 和真实 TUI，临时端口 `18123`，隔离的临时 session 目录，测试
provider 为 `recovery`。启动入口分别为：

```text
python -m kama_claude.core.app
python -m kama_claude.tui
```

## 验收结果

| 场景 | 结果 | 观察 |
| --- | --- | --- |
| 初始模式 | PASS | Header 显示 `ASK · 询问模式` |
| `/mode` | PASS | 显示当前模式；`/mode ask` 可切回 Ask |
| F2 切换 | PASS | Header 在 `ASK` 与 `FULL ACCESS` 间切换，并显示通知 |
| Ask 权限卡片 | PASS | `write_file` 出现两项：允许本次、拒绝本次 |
| Ask 等待时长 | PASS | 权限卡片保持挂起约 22.8 秒，没有超时或自动放行 |
| 同一 session 重复 Ask | PASS | 新 session 再次运行仍出现 Ask 权限卡片 |
| 挂起时切换模式 | PASS | F2 切到 Full 后原权限卡片仍在；切回 Ask 后可继续处理 |
| `allow_once` | PASS | 选择 `1` 后显示 `allowed (once)`，run 完成 |
| TUI 重连 | PASS | Core 重启期间断线，重连后恢复同一 session |
| Core 重启默认值 | PASS | 重连后的 header 回到 `ASK · 询问模式` |
| session 隔离 | PASS | IPC 自动化测试验证 A/B session 分别保持 Full/Ask |
| Full Access 基线 deny | PASS | 权限单元测试验证 Full Access 不绕过基线危险操作拒绝 |

本轮没有修改 Recovery 状态机，也没有为手工验收添加持久化权限规则。
