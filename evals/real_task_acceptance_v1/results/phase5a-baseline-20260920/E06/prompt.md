# E06 — 在多文件调用链中定位真正的 bug

请在当前工作区根目录完成任务。先阅读 README、公开测试和相关实现，复现
当前失败。公开失败出现在 shop/service.py 的报价调用，但请沿着调用链确认
默认税率的真实来源；不要只针对公开样例硬编码结果。

契约如下：

* shop.config.default_tax_rate() 返回项目默认税率 0.20；
* total_with_tax(amount) 在未传 rate 时使用这个默认值；
* 传入显式 rate 时必须使用显式值；
* quote(items) 先求和，再复用相同的含税计算逻辑；
* 计算结果保留两位小数。

修复应保持模块的通用行为，不修改测试或工作区之外的文件。修改后重新读取
涉及实现文件，并运行
python -m unittest discover -s tests -p "test_public.py" 验证，确认完成后再结束。
