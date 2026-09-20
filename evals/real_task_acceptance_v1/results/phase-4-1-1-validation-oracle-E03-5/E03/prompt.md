# E03 — 修复 settings merge 的边界语义（semantic merge）

请在当前工作区根目录中完成这个真实代码任务。当前目录就是项目根目录。

阅读 `README.md`、实现和公开测试，先运行公开测试观察失败，再修复
`merge_settings(base, override)`。完整契约是：字典递归合并；所有 key 大小写不敏感，
输出 key 统一为小写；override 中的 `None` 删除对应 key；列表和标量整体替换；输入
的 `base` 与 `override` 都不能被修改。请根据项目说明实现通用逻辑，不要针对公开样例
硬编码。

只修改实现文件，不修改测试或工作区之外的文件。每次修正后重新读取实现并重新运行
`python -m unittest discover -s tests -p "test_public.py"`，确认完整语义后再结束。
