# E14 — 跨模块接口的向后兼容

请在当前工作区根目录完成任务。先阅读 README、公开测试，并搜索 users 包中
`find_user` 的所有调用方，运行 canonical command 复现失败。

新需求是：查询接口可以通过 `include_inactive=True` 找到 inactive 用户，并由 api 返回
包含 `id`、`name`、`status` 的字典。旧的 service 和 report 调用仍只传 user_id，必须
继续得到原来的 active 用户/显示文本行为。请修改接口时检查所有 usages，不要只让新调用
通过；不要修改测试或工作区之外的文件。修改后重新读取相关实现文件并运行
`python -m unittest discover -s tests -p "test_public.py"` 验证。
