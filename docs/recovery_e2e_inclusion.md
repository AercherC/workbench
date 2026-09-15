# Recovery E2E 默认测试入口核验

## 结果

Recovery E2E 可独立运行，也被默认 `tests/` 入口收集：

```text
python -m pytest tests/integration/test_runtime_recovery_e2e.py -q
4 passed

python -m pytest tests/ -q
383 passed
```

`pytest tests/ --collect-only -q` 的结果为 383 项，其中包含
`test_real_daemon_recovery_matrix[...]` 的 4 个参数化场景。测试文件中没有
`skip` 或 `xfail` 标记。

## 覆盖内容

E2E 使用真实 daemon、真实 IPC 和独立临时 session 目录，覆盖：

- daemon 运行中的 Recovery；
- daemon 重启后的同一 run 恢复；
- 重复消息与完成态幂等；
- Recovery 失败后的清理和下一次运行隔离。

测试专用 provider 为不同 run 使用不同 tool-use id，同时在同一 run 跨 daemon
重启时保持 id 稳定，避免测试历史互相污染。

