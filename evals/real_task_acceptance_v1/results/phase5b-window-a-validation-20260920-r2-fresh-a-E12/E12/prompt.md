# E12 — 从代码结构恢复完整契约

请在当前工作区根目录完成任务。先阅读 README、公开测试，以及 catalog 下的类型定义、
调用方和相邻 helper，运行 canonical command 复现失败。

修复 `catalog.search.build_search_document` 的行为。不要只让公开样例通过：完整契约分散
在 `Product` 的 type hints、`labels.py` 的公共 helper、`tokens.py` 的调用方式和 search
调用方中。保留旧字段结构；标题缺失时使用 helper 的 fallback，标题和 alias 产生的
search terms 必须遵循现有 token helper 的规则。不要修改测试或工作区之外的文件。修改后
重新读取涉及实现文件，并运行 `python -m unittest discover -s tests -p "test_public.py"`
验证，确认完成后再结束。
