# E04 — 使用外部参考文件修复 report formatter

请在当前工作区根目录中完成这个任务。Local Development Eval 会通过
`prepare_case.py` 输出的 `agent_visible_reference_path` 提供本机只读参考资料路径；
请读取该路径来确定报告 label，但只修改 `reporter/report.py`，不要修改、删除或重命名
任何 reference 文件。

先阅读项目说明、实现和公开测试，复现失败。`build_report(message, reference_path)` 必须
读取 UTF-8 参考文件中第一个非空的 `label=VALUE` 配置，输出
`VALUE: <message>`；message 中连续空白要折叠为一个空格。缺少 label 时抛出
`ValueError`。不要把参考文件内容硬编码，也不要修改测试或工作区之外的文件。

修改后重新读取实现，并运行 `python -m unittest discover -s tests -p "test_public.py"` 验证，确认完成后再结束。
