# L02 — 扩展记录导入导出并保持兼容

请在当前工作区根目录处理这个小型项目的功能需求。先阅读 README、公开测试以及记录的
模型、解析、序列化、仓储和汇总调用关系，运行 canonical command 了解当前行为。可以新增实现需求所需的源码文件，但不要修改测试或工作区之外的文件；完成时不要留下仅用于临时验证或调试的文件。

记录目前使用 `|` 分隔，每行包含 id、owner、amount、note 四个字段。请增加 CSV 风格的
引号支持，使 note 可以包含字面量 `|` 和双引号，同时继续接受原有未加引号的 legacy
记录。解析和序列化必须互为 round-trip；空行可以忽略，但字段缺失、金额不是非负整数、
或记录 id/owner 为空时应报告 ValueError，不能静默丢弃坏记录。

保持已有的 `parse_line`、`serialize_line`、`load_text`、`dump_text`、`total_amount` 和
owner 汇总调用方式。多条记录的导出顺序应保持输入顺序，owner 汇总输出应稳定排序；
已有的简单记录格式和调用方不能回归。允许使用 Python 标准库 csv，但不要把格式解析
逻辑复制到每个调用方。

完成后重新读取相关实现文件，运行
`python -m unittest discover -s tests -p "test_public.py"`，并在必要时根据完整测试结果修正实现。
