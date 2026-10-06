# HC01 difficulty rationale

- **定位：**症状出现在 repeatable option 的值序列，根因涉及 omitted-value 标记如何进入 Click parser 与 `flag_value` 的绑定。
- **推理：**需要把 option 声明、逐 token 解析和最终 tuple 结果连起来，同时保留普通显式值的顺序与重复语义。
- **为什么不是盲目改字面量：**将所有缺值都替换成 `flag_value` 会改变显式值及普通 repeatable option；必须只处理省略值分支。
- **公平性：**指令给出最小复现和精确期望，公开回归覆盖显式值，隐藏用例只扩展连续省略值边界；任务使用冻结的 Click 源码与本地 pytest。
