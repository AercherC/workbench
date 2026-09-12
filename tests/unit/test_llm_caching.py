"""
Anthropic provider 增量缓存单元测试（对齐官方 agent 循环缓存模式）。

职责：验证 _with_incremental_cache 的滚动断点行为——最后一条消息挂 cache_control、
调用方消息列表不被修改、单条消息（无可增量缓存前缀）原样返回。
架构位置：位于测试层，不参与生产运行。
主要流程：纯函数输入输出断言 + 不可变性反证。
"""

from __future__ import annotations

from kama_claude.core.llm.provider import _with_incremental_cache

_MARK = {"type": "ephemeral"}


# 功能：单条消息（首步调用/一次性压缩请求）原样返回，不添加缓存断点
# 设计：单条消息没有可增量缓存的前缀，标记只会白白产生 1.25x 缓存写开销；
# 同时断言 content 为 str 时未被转换为 block list（防止意外改写请求形态）
def test_single_message_returned_unchanged() -> None:
    messages: list[dict[str, object]] = [{"role": "user", "content": "goal"}]
    result = _with_incremental_cache(messages)
    assert result == messages
    assert isinstance(result[0]["content"], str)


# 功能：多轮消息的最后一条（str content）被标记为滚动缓存断点
# 设计：str 是 goal 形态的首步之后最常见形态之一；断言 content 转为带 cache_control
# 的 text block，且前面所有消息原样保留（前缀完整性是缓存命中的前提）
def test_multi_turn_marks_last_message_string_content() -> None:
    messages: list[dict[str, object]] = [
        {"role": "user", "content": "goal"},
        {"role": "assistant", "content": [{"type": "text", "text": "hi"}]},
        {"role": "user", "content": "next question"},
    ]
    result = _with_incremental_cache(messages)
    assert len(result) == 3
    tail = result[-1]["content"]
    assert isinstance(tail, list) and len(tail) == 1
    block = tail[0]
    assert block["type"] == "text"
    assert block["text"] == "next question"
    assert block["cache_control"] == _MARK
    assert result[0]["content"] == "goal"


# 功能：最后一条为 block list（tool_result 形态）时最后一个 block 被标记
# 设计：agent 循环中调用 LLM 前消息末尾恒为 tool_result user 消息，这是主路径；
# 断言只有最后一个 block 拿到 cache_control（Anthropic 断点以块为单位）
def test_multi_turn_marks_last_block_of_list_content() -> None:
    messages: list[dict[str, object]] = [
        {"role": "user", "content": "goal"},
        {
            "role": "user",
            "content": [
                {"type": "tool_result", "tool_use_id": "u1", "content": "a"},
                {"type": "tool_result", "tool_use_id": "u2", "content": "b"},
            ],
        },
    ]
    result = _with_incremental_cache(messages)
    tail_blocks = result[-1]["content"]
    assert isinstance(tail_blocks, list)
    assert "cache_control" not in tail_blocks[0]
    assert tail_blocks[1]["cache_control"] == _MARK


# 功能：函数不修改调用方的消息列表（loop 的存活列表必须保持干净以便持久化）
# 设计：深对比调用前后——若实现走捷径原地改写 messages，会话持久化与等价性测试
# 都会被污染，这是本函数最重要的安全边界
def test_caller_message_list_not_mutated() -> None:
    import copy

    messages: list[dict[str, object]] = [
        {"role": "user", "content": "goal"},
        {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "u1", "content": "a"}]},
    ]
    snapshot = copy.deepcopy(messages)
    _with_incremental_cache(messages)
    assert messages == snapshot


# 功能：content 为空列表或缺失时防御性返回拷贝而不崩溃
# 设计：loop 对 malformed 历史有一定容忍（trim orphan 等），缓存标记不能成为
# 新的崩溃点；断言返回值仍是两条消息且无异常
def test_degenerate_content_handled() -> None:
    empty_list: list[dict[str, object]] = [
        {"role": "user", "content": "g"},
        {"role": "user", "content": []},
    ]
    result = _with_incremental_cache(empty_list)
    assert len(result) == 2
    missing: list[dict[str, object]] = [
        {"role": "user", "content": "g"},
        {"role": "user"},
    ]
    result = _with_incremental_cache(missing)
    assert len(result) == 2
