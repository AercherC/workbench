# E09 — 修复新需求并处理回归

请在当前工作区根目录完成任务。先阅读 README、实现和完整公开测试，运行
canonical command 复现当前状态。

请把 versions.parser.parse_version 扩展为同时接受：

* 1.2 这种没有前缀的版本；
* 历史上已经支持的 v1.2 这种带前缀的版本；
* 两种形式都允许首尾空白；
* 版本必须是两个非负十进制整数段，非法格式抛出 ValueError。

不要用会破坏旧调用的全局字符串拼接。修改后必须重新运行完整
python -m unittest discover -s tests -p "test_public.py"；如果第一次修改导致
已有测试回归，修正实现后再结束。不要修改测试或工作区之外的文件。
