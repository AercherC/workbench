实现一次跨文件的配置字段迁移，并保持整个调用链一致。

任务要求：

1. 将公开配置字段 `window` 统一改名为 `lookback_days`。
2. `ReportConfig.lookback_days` 的默认值必须是 7。
3. `parse_config` 必须从配置 JSON 的 `lookback_days` 读取该字段，并拒绝小于等于 0 的值。
4. `build_report` 必须使用 `config.lookback_days` 过滤记录；不能只修改 dataclass 而留下旧调用方。
5. CLI 必须提供 `--lookback-days`，并且输出 JSON 使用 `lookback_days` 键。
6. 整个 `reports` 实现中不得残留旧的活动字段名 `window`，也不要保留一个只为通过局部测试的旧别名。
7. 保持已有报告筛选行为和 `include_empty` 行为不变。

这是一个真实的 4 文件迁移任务：请先阅读 config、parser、service、CLI 和现有测试，再逐文件修改，最后运行完整的 canonical public test，并做一次跨模块检查。不要修改 tests 或工作区之外的文件。完成时不要留下仅用于临时验证或调试的文件。

canonical public test command: `python -m unittest discover -s tests -p "test_public.py"`
可以新增实现需求所需的源码文件，但不要修改测试或工作区之外的文件；完成时不要留下仅用于临时验证或调试的文件。
