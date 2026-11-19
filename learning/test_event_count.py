"""使用脚本 Provider 验证显式计数入口的选择和来源合同。"""

import json

import pytest

from learning.event_count import EventEvidence, EventSelectionError, count_events
from learning.test_project_memory import ScriptProvider
from nanobot.providers.base import LLMResponse


class SelectionProvider(ScriptProvider):
    """保留真实入口产生的请求，固定返回独立于实现的选择。"""

    def __init__(self, content, finish="stop"):
        super().__init__()
        self.response = LLMResponse(content=content, finish_reason=finish)

    async def chat(self, messages, **kwargs):
        self.requests.append(messages)
        return self.response


def candidate(event, source, quote, *, excerpt=None):
    """构造已审核的用户报告投影。"""
    return EventEvidence.from_reference(event, {
        "role": "user", "report_role": "latest_report", "source": source,
        "observed": "2025-06-30T12:00:00Z", "effective": "2025-06-30T12:00:00Z",
        "quote": quote, "canonical_value": quote,
    }, excerpt=excerpt)


@pytest.mark.asyncio
async def test_count_renders_distinct_events_with_only_included_sources():
    question = "How many community cleanups did I join this month?"
    at = "2025-06-30T13:00:00Z"
    park = "I plan to join the next park cleanup."
    beach = "I helped at a beach cleanup a while back."
    rows = [
        candidate("river", "s/1", "I helped clean the river on June 5."),
        candidate("river", "s/2", "I collected bottles at the June 5 river cleanup."),
        candidate("park", "s/3", f"{park} {beach}", excerpt=park),
        candidate("beach", "s/3", f"{park} {beach}", excerpt=beach),
    ]
    provider = SelectionProvider(
        '{"decisions":[["1","include"],["2","include"],["3","exclude"],["4","uncertain"]]}'
    )
    result = await count_events(provider, question, at, rows)
    assert result.count == 1
    assert result.events == ((rows[0], rows[1]),)
    assert result.render().splitlines() == [
        "Distinct events supported by the supplied evidence: 1.",
        "1. I helped clean the river on June 5. [source: s/1] "
        "I collected bottles at the June 5 river cleanup. [source: s/2]",
        "Some supplied evidence was uncertain and did not contribute to the count.",
        "This count covers only the supplied evidence.",
    ]
    request = json.loads(provider.requests[0][1]["content"])
    assert (request["question"], request["question_at"]) == (question, at)
    assert [row["source"] for row in request["candidates"]] == ["s/1", "s/2", "s/3", "s/3"]
    assert [row["excerpt"] for row in request["candidates"][2:]] == [park, beach]


@pytest.mark.asyncio
@pytest.mark.parametrize(("content", "finish"), [
    ('{"decisions":[["9","include"]]}', "stop"),
    ('{"decisions":[["1","include"],["1","exclude"]]}', "stop"),
    ('{"decisions":[]}', "stop"),
    ('{"decisions":[["1","include"]],"answer":"Unsupported detail"}', "stop"),
    ('{"decisions":[', "stop"),
    ('{"decisions":[["1","include"]]}', "length"),
])
async def test_invalid_selection_cannot_render_a_count(content, finish):
    rows = [candidate("river", "s/1", "I helped clean the river on June 5.")]
    with pytest.raises(EventSelectionError):
        await count_events(SelectionProvider(content, finish), "How many?", "2025-06-30", rows)
