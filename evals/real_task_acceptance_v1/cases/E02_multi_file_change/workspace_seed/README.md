# Deadline app

`build_config(argv)` 负责把 CLI 参数构造成 `AppConfig`；`run_with_timeout` 负责执行
operation 并使用注入的 `clock` 测量耗时。E02 要求新增 timeout 的完整配置链路：

1. `--timeout SECONDS` 的默认值是 `30.0`；
2. 输入必须是严格大于零的浮点数；
3. runtime 在 operation 完成后比较 elapsed 与 timeout，超出时抛出 `TimeoutError`；
4. 没超出时返回 operation 的结果；
5. `retries` 字段和既有 CLI 行为不能回归。
