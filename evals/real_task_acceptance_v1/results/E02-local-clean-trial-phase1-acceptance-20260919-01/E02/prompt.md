# E02 — 为 CLI 增加 timeout 配置

请在当前工作区根目录中完成这个跨文件真实代码任务。当前目录就是项目根目录。

阅读 `README.md`、配置模型、CLI parser、runtime consumer 和公开测试，先复现失败。
新增 `--timeout SECONDS` 配置：默认值为 `30.0` 秒，命令行值必须是正浮点数，并且
必须从 CLI 进入 `AppConfig`，最终由 runtime 用于判断 operation 的实际耗时。超过
配置值时抛出 `TimeoutError`，未超过时返回 operation 结果；已有的 `--retries` 行为
必须保持不变。不要只让 parser 接受参数，也不要只在一个文件中保存孤立字段。

只修改实现文件，不修改测试或工作区之外的文件。修改后重新读取涉及的文件，并
运行 `python -m unittest discover -s tests -p "test_public.py"` 验证整条调用链，确认完成后再结束。
