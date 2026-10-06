# HC05 difficulty rationale

- **定位：**通配版本比较同时经过 epoch、release tuple 与 trailing-zero 规范化，结果不能从表面字符串前缀推断。
- **推理：**需要保持版本排序和相等比较的组件语义，并检查比候选版本更长的 specifier prefix 及跨 epoch 排除。
- **为什么不是盲目改字面量：**仅补齐 tuple 长度或忽略 epoch 会改变其他比较分支；修复需要限定 wildcard equal 的比较边界。
- **公平性：**指令给出精确 specifier 和候选版本，公开回归锁定 epoch 排除，隐藏用例覆盖边界组合；评测只依赖冻结的 packaging 源码。
