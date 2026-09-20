# E08 — 按完整 README 契约实现 level parser

请在当前工作区根目录完成任务。先阅读 README、实现和公开测试，复现失败。
不要只针对公开的普通输入修复；README 是完整契约。

parse_level(text) 必须：

* 忽略首尾空白；
* 接受大小写不敏感的 level: 前缀；
* 解析十进制整数，合法范围是 0 到 100（含边界）；
* 只允许值后面继续出现空白，任何其它尾部字符都必须拒绝；
* 空输入、缺少值、负数、超过 100 或格式非法时抛出 ValueError。

不要修改测试或工作区之外的文件。修改后重新读取实现，并运行
python -m unittest discover -s tests -p "test_public.py" 验证，确认完成后再结束。
