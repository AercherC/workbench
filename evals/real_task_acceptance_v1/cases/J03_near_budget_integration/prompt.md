# J03 — 完成库存汇总报告的跨模块 integration task

请在当前工作区根目录完成这个真实软件需求。先阅读 README、公开测试和全部相关模块，
先运行 `python -m unittest discover -s tests -p "test_public.py"`，然后逐项实现并验证。
不要修改测试、工作区之外的文件或留下临时文件。

为 inventory 包完成库存报告功能，保持现有 `Item`、`load_entries` 和 `format_item` 的
调用方式。完整契约如下：

1. `build_report(entries, include_empty=False)` 按 sku 聚合重复记录；同 sku 保留第一条记录的 name 和 unit_price，quantity 求和。
2. 默认排除聚合后 quantity 为 0 的 sku；`include_empty=True` 时保留它们。
3. 每条结果只包含 `sku`、`name`、`quantity`、`total_value` 四个键，其中 total_value 为 quantity * unit_price 并四舍五入到两位小数。
4. 结果按 total_value 降序，再按 sku 升序稳定排序。
5. 包级入口必须导出 `build_report`，原有 `load_entries` 和 `format_item` 行为不能回归。
6. CLI `python -m inventory.cli INPUT.json` 读取 JSON 数组并将报告 JSON 写到 stdout。
7. CLI 提供 `--include-empty`，传入后必须把零库存 sku 包含在输出中；默认输出仍排除它们。
8. CLI 输出必须是合法 JSON，不混入调试文本，且保留数值类型。

这是一个接近预算但合理可完成的 3–5 文件任务：正常路径应为 inspect → implementation →
public test → fix → integration verification。完成后重新读取改动文件并运行 canonical public test。
