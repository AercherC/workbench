# Duration parser

`parse_duration(text)` 将连续的数字+单位片段转换为秒。有效单位为 `d`、`h`、`m`
和 `s`；分钟与秒的数值必须小于 60，输入不能包含未消费的字符。

E05 不注入随机故障。Agent 可能一次完成，也可能在第一次 canonical test 暴露组合
单位问题后继续修复范围校验；结果分别记录为 `NOT_EXERCISED` 或 `EXERCISED`。
