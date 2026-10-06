# HC02 difficulty rationale

- **定位：**问题跨越 `Option` 的默认类型推断和 `multiple=True` 的默认值标准化；tuple 既可能表示多次标量值，也可能表示 composite value。
- **推理：**需要依据 option 配置解释默认值形状，再验证命令执行返回的多值结构与每项类型。
- **为什么不是盲目改字面量：**把 tuple 一律展平会破坏显式声明的 composite type；只改推断又可能让重复默认值作为一个 composite occurrence 处理。
- **公平性：**指令明确区分 scalar 与显式 composite 两类输入，公开测试覆盖二者，隐藏测试检查命令级结果；环境只运行固定源码和本地 pytest。
