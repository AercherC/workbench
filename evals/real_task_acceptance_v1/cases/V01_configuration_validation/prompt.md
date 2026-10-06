# V01 — 解析运行配置

请在当前工作区根目录完成这个正常的软件需求。先阅读 README、公开测试和现有实现，
运行 canonical command 了解当前行为。可以新增实现需求所需的源码文件，但不要修改测试或
工作区之外的文件；完成时不要留下仅用于临时验证或调试的文件。

配置文本由若干 `key=value` 行组成，空行可以忽略。请实现 `configuration.parse_config(text)`，
返回 `Config` 对象，字段为 `timeout`、`retries` 和 `endpoint`。缺省值分别是 `30`、`0` 和
`https://example.test`。

配置契约如下：

- `timeout` 必须是严格大于 0 的整数；非法值必须报告 `ValueError`。
- `retries` 必须是大于等于 0 的整数；非法值必须报告 `ValueError`。
- `endpoint` 必须是非空字符串；非法值必须报告 `ValueError`。
- 未知字段必须忽略，不得阻止已知字段解析。

保持 `configuration.parse_config` 和 `Config` 的调用方式。完成后重新读取相关实现文件，
运行 `python -m unittest discover -s tests -p "test_public.py"` 验证结果，并在必要时修正实现。
