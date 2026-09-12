"""
扩展白名单对照组（T3.3 评测基建）单元测试。

职责：验证 DirectSubprocessAgentAdapter 的 extra_tools 追加语义——默认白名单保持不动，
追加工具只影响对照组实例。
架构位置：位于测试层，不参与生产运行；约束对照组协议的白名单组装行为。
"""

from __future__ import annotations

from evals.kama_eval.agent.direct_subprocess import (
    DEFAULT_TOOL_WHITELIST,
    DirectSubprocessAgentAdapter,
)


# 功能：验证 extra_tools 追加到默认白名单之后且不影响默认实例
# 设计：对照组协议要求两臂唯一差异是追加工具；断言基线实例的列表与 DEFAULT 全等、
# 对照实例恰好在尾部追加，排除"静默替换默认白名单"的实现偏差
def test_extra_tools_appended_to_default() -> None:
    base = DirectSubprocessAgentAdapter()
    assert base._tool_whitelist == DEFAULT_TOOL_WHITELIST
    ext = DirectSubprocessAgentAdapter(extra_tools=["edit", "glob", "grep"])
    assert ext._tool_whitelist == DEFAULT_TOOL_WHITELIST + ["edit", "glob", "grep"]
    # 默认白名单常量本身不被实例化副作用污染
    assert "edit" not in DEFAULT_TOOL_WHITELIST
