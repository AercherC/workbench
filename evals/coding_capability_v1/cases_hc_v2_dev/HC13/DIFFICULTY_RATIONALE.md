# HC13 difficulty rationale

事件投影同时约束每账户 revision、event_id 幂等、余额不透支和 batch 原子性。单个
账户的 happy path 不能证明跨账户状态隔离或失败回滚；target/hidden/regression 只检查
这些公开行为，不要求特定投影实现。
