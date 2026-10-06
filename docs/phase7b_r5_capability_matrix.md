# Phase 7B-R5 HC-v2 能力矩阵（造题前冻结）

本矩阵固定六类主要能力。每题指定一个 primary capability，可另有 secondary capabilities；难度来自可观察行为所需的真实依赖和契约，不以修改文件数、特定补丁形状或当前 Agent 成败评分。

| Code | Primary capability | 需要呈现的结构依赖 | 典型可观察失败 |
|---|---|---|---|
| A | Cross-module localization | 外部症状经过 facade / producer / owner / consumer，问题位置不能仅由报错行确定 | 修错兼容 helper、只改入口而遗漏共享 owner |
| B | State / lifecycle consistency | 状态转移、持久化或重放与读取视图一致 | 重复操作改变结果、恢复后状态漂移 |
| C | Negative-path error handling | 输入校验和错误传播跨调用边界 | 非法输入被静默接受、错误类型或状态不符 |
| D | API / data-contract consistency | 解析、内部表示、序列化与公开 API 一致 | round-trip 丢字段或类型、等价值不一致 |
| E | Backward-compatible behavior change | 新行为与旧格式/默认值/公开接口共存 | 新路径正常但旧调用方回归 |
| F | Long-horizon diagnose → patch → verify | 多阶段操作与中间状态形成闭环 | 修复单阶段症状、未完成跨阶段验证 |

## 题目结构约束

- Fixture 应包含能解释行为的源码和公开契约；instruction 只描述外部行为、边界和兼容要求。
- Target、hidden、regression 测试行为，不检查文件数、内部 helper 或 oracle 补丁文本。
- 每题记录 source/provenance、primary/secondary capability、difficulty rationale、expected failure mode、expert time estimate、oracle 与 verification strategy。
- `expected_failure_mode` 仅用于作者审查，不进入 grader。
- 每题在首次正式 Agent 运行前完成 baseline target fail、regression pass、NOP fail、fresh oracle 5/5、hidden/workspace 隔离和只读质量审查。
- Dev 可以参考当前 Agent 表现迭代出题方法；test 不得用当前 Agent 结果筛题或调整同版内容。
