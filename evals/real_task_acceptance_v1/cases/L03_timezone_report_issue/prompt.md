# L03 — Usage report 的跨时区 issue

这是一个接近 GitHub issue 的综合任务。请在当前工作区根目录先阅读 README、公开测试和
整个 `usage_report` 调用链，再运行 canonical command 复现现象。可以新增实现需求所需的源码文件，但不要修改测试或工作区之外的文件；完成时不要留下仅用于临时验证或调试的文件。也不要假定某一个模块就是 root cause。

Issue 报告：来自不同地区的 usage event 在 daily report 中偶尔被算到错误日期；有些坏
event 消失而没有错误；JSON 和 CSV 报告在相同输入下的总量也可能不一致。事件是包含
`user`、`occurred_at`、`units` 的 mapping，时间戳可以带显式 UTC offset 或结尾 `Z`。

请修复完整调用链，使报告按请求的 IANA timezone 解释本地 calendar day：带 offset 的
时间必须保留其瞬时含义，`Z` 视为 UTC，naive timestamp 按 UTC 处理。非法时间戳、缺少
用户、负 units 等输入必须抛出 ValueError，不能静默跳过。保留旧的
`summarize(events, day)` UTC 调用方式；JSON 与 CSV 必须来自同一份聚合结果，包含一致的
总 units 和按用户稳定排序的明细。CLI 的 `--day`、`--timezone` 和 `--format` 也要使用
相同逻辑。

题本运行环境不额外安装第三方 tzdata；请保留并复用项目中已有的 `timezone_for` resolver，
它对公开使用的 `UTC` 和 `Asia/Shanghai` 提供确定性支持，再对未知名称报告 ValueError。

任务描述只给出业务现象和期望行为；请自行定位跨模块根因。完成后重新读取相关实现文件，
运行 `python -m unittest discover -s tests -p "test_public.py"`，并用完整测试结果确认没有
回归后再结束。
