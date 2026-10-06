# HC12 difficulty rationale

- **定位：**`Parameter.get_default` 用于取值和生成 help，随后 `process_value` 才应转换执行值；两处调用时机共同决定转换次数。
- **推理：**需区分默认值取回、callable default 求值、help 展示和真正命令执行，同时维持 explicit argv 与 `default_map` 的转换行为。
- **为什么不是盲目改字面量：**只删一处 cast 可能让执行值未转换或让 help 触发副作用；应明确默认值读取与参数处理的职责边界。
- **公平性：**指令给出转换次数及两类输入兼容要求，公开回归与隐藏 help 用例分别观察执行和展示路径；固定的自定义 ParamType 使结果可重复。
