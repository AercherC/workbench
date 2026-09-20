# E10 — 顺着 stack trace 定位跨模块根因

请在当前工作区根目录完成任务。先阅读 README、公开测试和 api.py、parser.py、
model.py，运行 canonical command 复现失败。

请修复 telemetry.api.handle_event 的完整调用链：

* parser 必须继续把输入交给 model 层构造 Event；
* occurred_at 是 ISO-8601 时间；保留显式时区，结尾 Z 视为 UTC；
* name 要去掉首尾空白，空名称抛出 ValueError；
* 非法时间戳抛出 ValueError，而不是返回错误数据；
* api 返回 name 和 occurred_at 的规范化字符串。

异常入口位于 api.py，但不要只修改异常抛出点；沿着 parser 到 model 的调用链
定位真正的数据转换问题。不要修改测试或工作区之外的文件。修改后重新读取
涉及实现文件，并运行
python -m unittest discover -s tests -p "test_public.py" 验证，确认完成后再结束。
