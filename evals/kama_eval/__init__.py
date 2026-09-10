"""
KamaEval：KamaClaude Agent 评测框架（外部测试层）。

不修改 Agent 核心，通过真实 AgentRunner 在隔离 workspace 中执行用例，
再用确定性评分器判定业务结果。
"""
