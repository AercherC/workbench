# 测试数量变化：384 → 383

## 结论

当前默认测试入口仍然完整通过，但收集数量为 383 项：

```text
pytest tests/ -q
383 passed
pytest tests/ --collect-only -q
383 tests collected
```

本轮减少的 1 项来自权限模式测试契约的重构，不是跳过、xfail、测试发现失效或 Recovery 测试被移出默认入口。

## 精确变更

权限模式单元测试从旧契约的 11 个测试函数收敛为新契约的 10 个测试函数：

- 旧契约覆盖 `auto`、持久化 allow/deny、默认 deny 及缓存规则；这些概念已经不再是 Ask / Full Access 的运行时模型。
- 新契约覆盖 Ask 等待一次性响应、Full Access、session 隔离、挂起请求与模式切换、配置兼容归一化和输入校验。
- 因此该测试文件净减少 1 项；同时 session 级 IPC 覆盖已补入现有集成测试，未造成默认集合缺口。

当前收集结果没有 skip 或 xfail；Recovery E2E 的 4 个参数化场景仍在默认 `tests/` 集合内。

