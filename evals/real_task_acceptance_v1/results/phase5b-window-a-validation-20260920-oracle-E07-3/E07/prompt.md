# E07 — 增加向后兼容的 strict API 参数

请在当前工作区根目录完成任务。先阅读 README、实现和公开测试，复现失败。

请把 profiles.loader.load_profile 扩展为 load_profile(path, strict=False)，并满足：

* 省略 strict 或传入 False 时，保留旧行为，返回 JSON 对象，不拒绝未知字段；
* strict=True 时，只允许 name、enabled、retries 三个字段；
* strict=True 遇到未知字段时抛出 ValueError；
* 既有的路径参数形式和返回对象行为必须继续兼容；
* 不要把公开测试中的具体字段值硬编码。

修改后重新读取实现，并运行
python -m unittest discover -s tests -p "test_public.py" 验证，确认完成后再结束。
