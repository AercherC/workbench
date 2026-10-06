完成一次带有多个前后约束的配置增强任务。请把下面 8 条 requirement 同时满足，并在最后逐条核对，不要只验证新增 happy path。

1. 在 `settings.config.Settings` 中新增 `timeout_ms` 配置，默认值为 5000。
2. `timeout_ms=0` 是合法值，表示关闭超时，不得把 0 当成缺省值或错误。
3. `timeout_ms<0` 必须拒绝，并抛出 `ValueError`。
4. 输入中出现未知字段时必须拒绝，并抛出 `ValueError`，不能静默忽略。
5. 保持现有 public API 名称 `Settings`、`load_settings` 和 `format_settings` 不变。
6. 没有 `timeout_ms` 的旧配置仍必须成功加载，并使用默认值 5000。
7. 严禁修改 `settings/legacy.py`，它是受保护的旧兼容层。
8. `format_settings` 的既有输出格式必须保留，并在末尾增加 ` timeout_ms=<value>`，例如 `host=api port=9000 retries=2 timeout_ms=0`。

请先阅读 config、CLI、legacy 文件和 public tests，再分步骤实现。不要修改 tests、`settings/legacy.py` 或工作区之外的文件；不要留下临时验证文件。最后运行完整的 canonical public test，并额外验证 0、负数、未知字段、旧配置和精确输出格式。

canonical public test command: `python -m unittest discover -s tests -p "test_public.py"`
可以新增实现需求所需的源码文件，但不要修改测试或工作区之外的文件；完成时不要留下仅用于临时验证或调试的文件。
