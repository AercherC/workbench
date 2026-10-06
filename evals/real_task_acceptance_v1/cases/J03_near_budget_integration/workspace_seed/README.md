# Inventory report

`inventory.model` 定义数据结构，`inventory.loader` 负责把 JSON 行转换为 `Item`，
`inventory.report` 是聚合和排序的业务层，`inventory.cli` 是文件到 stdout 的集成入口。
本任务要求保持旧的 `format_item` 字符串格式，同时补齐报告链路。
