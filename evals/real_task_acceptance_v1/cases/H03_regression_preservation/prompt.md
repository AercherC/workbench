在已有文本规范化功能上新增 `slug` 模式，同时保持旧行为不回归。

要求：

1. 新增 `normalize(text, mode="slug")`，输出适合作为 URL slug 的小写文本。
2. slug 应把连续空白和标点归一为单个 `-`，去掉首尾 `-`，并保留 Unicode 字母和数字。
3. 保持已有三种模式完全不变：`plain` 保留规范化空白，`lower` 再转小写，`upper` 再转大写。
4. CLI 的 `--mode` 必须接受新值 `slug`，并继续接受原有模式。
5. 不要修改 tests 或工作区之外的文件；完成时运行完整的 canonical public test，并分别手工验证旧模式和 slug 的边界样例。不要留下临时验证文件。

这是一个“新增能力 + 保持旧行为”的任务。请先阅读 normalizer、pipeline/CLI 和测试，先实现新模式，再重新检查 A/B/C 三个旧行为，最后做全量验证。

canonical public test command: `python -m unittest discover -s tests -p "test_public.py"`
可以新增实现需求所需的源码文件，但不要修改测试或工作区之外的文件；完成时不要留下仅用于临时验证或调试的文件。
