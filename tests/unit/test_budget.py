"""
上下文令牌预算单元测试。

职责：验证上下文令牌预算的正常路径、错误边界和关键副作用，防止实现变更破坏既有契约。
架构位置：位于测试层，不参与生产运行；用于约束对应模块的公开行为和回归边界。
主要流程：通过夹具或 mock 准备输入，调用被测公开接口，再断言返回值、事件、状态或持久化结果。
"""

from __future__ import annotations

from kama_claude.core.compact.budget import truncate_tool_output, truncate_tool_results


def _make_tool_result_msg(content: str) -> dict:
    return {
        "role": "user",
        "content": [{"type": "tool_result", "tool_use_id": "id1", "content": content}],
    }


# 功能：验证 tool_result 内容未超过阈值时原文不变
# 设计：构造 7999 字符内容（刚好低于 8000），断言消息原样返回
def test_short_tool_result_untouched() -> None:
    text = "x" * 7999
    msgs = [_make_tool_result_msg(text)]
    result = truncate_tool_results(msgs, limit=8000, keep=4000)
    assert result[0]["content"][0]["content"] == text


# 功能：验证 tool_result 内容超过阈值时被截断并附加省略标记
# 设计：构造 10000 字符内容，断言截断后长度 < 原始，且包含省略标记字符串
def test_long_tool_result_truncated() -> None:
    text = "y" * 10_000
    msgs = [_make_tool_result_msg(text)]
    result = truncate_tool_results(msgs, limit=8000, keep=4000)
    truncated = result[0]["content"][0]["content"]
    assert len(truncated) < len(text)
    assert "chars omitted" in truncated
    assert truncated.startswith("y" * 4000)


# 功能：验证 tool_result 内容恰好等于阈值时不截断
# 设计：构造恰好 8000 字符内容，断言原文保持不变
def test_exact_limit_untouched() -> None:
    text = "z" * 8000
    msgs = [_make_tool_result_msg(text)]
    result = truncate_tool_results(msgs, limit=8000, keep=4000)
    assert result[0]["content"][0]["content"] == text


# 功能：验证 text 类型 block 不受截断影响
# 设计：构造含 text block 的 user 消息，内容超过阈值，断言内容原样返回
def test_non_tool_result_block_untouched() -> None:
    long_text = "a" * 20_000
    msgs = [{"role": "user", "content": [{"type": "text", "text": long_text}]}]
    result = truncate_tool_results(msgs, limit=8000, keep=4000)
    assert result[0]["content"][0]["text"] == long_text


# 功能：验证同一 user 消息含多个 tool_result 时各自独立判断截断
# 设计：构造一条消息含两个 tool_result，一短一长，断言只有长的被截断
def test_multiple_tool_results_independent() -> None:
    short = "s" * 100
    long = "l" * 10_000
    msgs = [{
        "role": "user",
        "content": [
            {"type": "tool_result", "tool_use_id": "a", "content": short},
            {"type": "tool_result", "tool_use_id": "b", "content": long},
        ],
    }]
    result = truncate_tool_results(msgs, limit=8000, keep=4000)
    blocks = result[0]["content"]
    assert blocks[0]["content"] == short
    assert "chars omitted" in blocks[1]["content"]


# 功能：验证 assistant 消息不被截断处理
# 设计：构造超长内容的 assistant 消息，断言原样返回
def test_assistant_message_untouched() -> None:
    text = "a" * 20_000
    msgs = [{"role": "assistant", "content": text}]
    result = truncate_tool_results(msgs, limit=8000, keep=4000)
    assert result[0]["content"] == text


# 功能：验证单文本截断助手短输出原样返回
# 设计：构造低于阈值的文本，断言 str 原样返回（loop 对每个工具结果调用此函数）
def test_truncate_tool_output_short_unchanged() -> None:
    text = "ok"
    assert truncate_tool_output(text) == text


# 功能：验证单文本截断助手超长输出按同口径截断
# 设计：断言与 truncate_tool_results 对同一内容的产物逐字节一致——两入口必须同口径，
# 否则 run 中截断与 resume 读历史截断会产生不同 messages
def test_truncate_tool_output_long_matches_message_truncation() -> None:
    text = "y" * 10_000
    single = truncate_tool_output(text)
    via_messages = truncate_tool_results([_make_tool_result_msg(text)])[0]["content"][0]["content"]
    assert single == via_messages
    assert single.startswith("y" * 4000)
    assert "chars omitted" in single


# 功能：验证单文本截断在恰好等于阈值时不截断
# 设计：边界值 8000 与 truncate_tool_results 的 test_exact_limit_untouched 对齐
def test_truncate_tool_output_exact_limit_unchanged() -> None:
    text = "z" * 8000
    assert truncate_tool_output(text) == text

