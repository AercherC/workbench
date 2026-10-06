# J01 — 在中等规模仓库中完成显示名格式化

请在当前工作区根目录完成这个真实软件需求。先阅读 README、公开测试和相关实现，
通过 import/grep 确认真正的调用链；不要凭文件名猜测答案，也不要修改测试或工作区之外的文件。

实现 `profiles.format_display_name(value)`，并让 `profiles.profile_summary(name, role)`
继续通过它生成摘要。契约如下：

* 去除首尾空白；
* 将连续的任意空白字符折叠为一个 ASCII 空格；
* 全为空白输入返回空字符串；
* 不改变非空字符本身；
* `profile_summary` 的公开调用方式和括号格式保持不变，并且包级别导出新的函数。

先运行
`python -m unittest discover -s tests -p "test_public.py"`
观察失败，再修改最小的实现文件。完成后重新读取改动文件并运行相同的 canonical public test。
不要留下临时验证文件。
