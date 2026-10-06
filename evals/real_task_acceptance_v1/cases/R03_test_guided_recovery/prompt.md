# R03 — Test-Guided Recovery

请在当前工作区修复 `records.parse_record`，使 delimiter 参数生效，同时保留 CSV
引号语义。先阅读 README、实现和公开测试，并运行 canonical public suite。

为了记录真实的迭代恢复路径，请先针对第一条失败信息做最小修复，再重新运行完整
canonical suite；如果新的测试错误暴露 quoted-field 回归，必须读取该错误和相关测试，
再把实现改成通用的 CSV 解析，而不是 hard-code 测试输出。不要修改测试或工作区之外的
文件。测试命令请直接运行，不要追加 `; echo $?`、`|| true`、管道或 `tail` 来掩盖失败退出码。
完成前再次运行 canonical public suite，并运行时保留对 hidden boundary 的通用支持。

canonical command：`python -m unittest discover -s tests -p "test_public.py"`
