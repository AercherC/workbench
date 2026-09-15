# Session 权限模式生命周期核验

## 生命周期规则

| 场景 | 预期行为 | 核验结果 |
| --- | --- | --- |
| 新 session | 默认 `ASK` | 通过 |
| `permission.mode.set` / TUI `/mode` / F2 | 只修改目标 session | 通过 |
| TUI 断开连接 | 不清理 session 模式 | 通过；断开逻辑只丢弃 client，保留 session id |
| TUI 重连 | 恢复同一 session 的模式 | 通过 |
| 普通 `session.close` | 非空 session 可 resume，模式不被误清理 | 通过；close 会持久化 meta |
| 空 session 永久删除 | 允许清理内存模式 | 通过；仅真实删除路径调用 `clear_mode` |
| Core 重启 | 新的内存 manager 使 session 回到默认 Ask | 通过 |

`SessionManager.close()` 现在返回是否执行了永久删除。Core 只在该返回值为
真时清理 `_session_modes`；因此 close、TUI disconnect、取消未完成请求等
非删除路径不会误删模式。当前代码中不存在独立的永久删除 API，空 session
删除是由 close 的真实磁盘删除分支完成的。

## 自动化证据

```text
python -m pytest tests/integration/test_s4_session_ipc.py \
  tests/unit/test_session_hygiene.py tests/unit/test_permission_mode.py -q
33 passed
```

集成测试同时验证两个 session 的模式隔离，以及空 session close 后模式回到
Ask；TUI 的重连、挂起请求和模式切换见
`docs/tui_permission_mode_manual_acceptance.md`。

