# R03 workspace

`parse_record(text, delimiter)` 应使用标准 CSV 语义：delimiter 只定义字段分隔符，
引号中的 delimiter 仍是字段数据。当前实现故意没有把 delimiter 传给 CSV reader。
