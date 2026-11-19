"""公开适配入口的真实路径及独立评分合同。"""
from types import SimpleNamespace

import pytest

from learning.public_eval import run_case, score_answers, read_langfuse
from learning.memory_control import ControlProvider


@pytest.mark.asyncio
async def test_schema_semantic_failure(tmp_path):
    case = {"id": "simple_python_0", "condition": "schema", "question": "Find triangle area, base 10 height 5",
            "function": {"name": "calculate_triangle_area", "description": "Area", "parameters": {
                "type": "dict", "properties": {"base": {"type": "integer"}, "height": {"type": "integer"}}, "required": ["base", "height"]}}}
    good = await run_case(case, "A", tmp_path / "good")
    bad = await run_case(case, "A", tmp_path / "bad", wrong=True)
    assert good["tool_score"]["correct"]
    assert bad["tool_score"]["structure"] and not bad["tool_score"]["correct"]
    assert bad["failure_stage"] == "schema/parameters"


def test_independent_denominators():
    rows = [{"case": "q", "group": g, "mode": "model", "answer": a} for g,a in [("A", "old"), ("B", "new")]]
    labels = [{"case": "q", "group": g, "answer": a, "correct": ok, "basis": "source checked"} for g,a,ok in [("A", "old", False), ("B", "new", True)]]
    assert score_answers(rows, labels)["delta_percentage_points"] == 100
    rows[1]["mode"] = "scripted rehearsal"
    assert score_answers(rows, labels)["paired_denominator"] == 0
    labels[0]["answer"] = "different"
    with pytest.raises(ValueError):
        score_answers(rows, labels)


def test_langfuse_projection():
    """v4 读回只请求有限字段，空结果不能冒充平台收件。"""
    requested = []
    page = SimpleNamespace(data=[SimpleNamespace(id="o", trace_id="t", type="GENERATION", level="DEFAULT", input="private", parent_observation_id="p", model="synthetic", usage_details={"input": 8, "output": 2})], meta=SimpleNamespace(cursor=None))
    def get_many(**kwargs):
        # 首次仅返回根 span，Generation 在下一页。
        requested.append(kwargs)
        if "cursor" not in kwargs:
            return SimpleNamespace(data=[], meta=SimpleNamespace(cursor="next"))
        return page

    client = SimpleNamespace(api=SimpleNamespace(observations=SimpleNamespace(get_many=get_many)))
    result = read_langfuse(client, "t")
    assert requested[0]["trace_id"] == "t" and requested[0]["fields"] == "core,basic,model,usage"
    assert requested[1]["cursor"] == "next"
    assert result == {"trace_id": "t", "observations": [{"id": "o", "type": "GENERATION", "level": "DEFAULT", "parent_observation_id": "p", "model": "synthetic", "usage_details": {"input": 8, "output": 2}}], "platform_received": True, "read_api": "observations_v2", "has_more": False}
    page.data = []
    assert not read_langfuse(client, "t")["platform_received"]


class MultiFactProvider(ControlProvider):
    """正常多候选抽取路径及可观察请求；不访问 QA gold。"""
    def __init__(self, *, extract=False):
        super().__init__()
        self.extract_mode = extract
        self.seen = []

    async def chat(self, messages, tools=None, **kwargs):
        import json
        from copy import deepcopy
        from nanobot.providers.base import LLMResponse
        from nanobot.llm_usage.types import LLMUsage
        self.seen.append(deepcopy(messages))
        if self.extract_mode:
            evidence = json.loads(messages[-1]["content"])
            candidates = [dict(kind="fact", text=text, quote=text, source=evidence["source"],
                               key_proposal="untrusted", effective=None, revision=False, shared=False)
                          for text in evidence["raw"].split(" | ")]
            response = LLMResponse(content=json.dumps({"candidates": candidates}))
        elif any("Create a compact replacement checkpoint" in str(m.get("content")) for m in messages):
            response = LLMResponse(content="No durable native facts in this scripted maintenance rehearsal.")
        else:
            response = await super().chat(messages, tools=tools, **kwargs)
        response.usage = LLMUsage.reported(input_tokens=8, output_tokens=2)
        return response


@pytest.mark.asyncio
@pytest.mark.parametrize("busy_read", [1, 2, None])
async def test_review_pause_restart_and_approved_context(tmp_path, monkeypatch, busy_read):
    import json
    from learning.public_eval import export_review, apply_review
    from learning.project_memory_runtime import ANSWER_GUIDANCE
    from nanobot.sdk.clients import SessionClient
    from nanobot.session.state import SessionOperationQueueFullError
    case = {"id": "multi-proposal", "condition": "cross-session", "question": "Alpha Beta Gamma Delta colors?",
            "sessions": [{"id": "source", "messages": [
                {"role": "user", "content": "Alpha is blue. | Beta is green. | Gamma is amber. | Delta is red.", "timestamp": "2024-01-01T00:00:00+00:00"},
                {"role": "assistant", "content": "Original assistant marker", "timestamp": "2024-01-01T00:00:00+00:00"}]}]}
    answer, extraction = MultiFactProvider(), MultiFactProvider(extract=True)
    directory = tmp_path / "run"
    reads = 0
    original_get = SessionClient.get

    async def get_with_backpressure(client, key):
        nonlocal reads
        if key == "source":
            reads += 1
            # 第一读来自 prepare_session，之后才是同步的初读和收尾读。
            if busy_read is not None and reads == busy_read + 1:
                raise SessionOperationQueueFullError("source read busy")
        return await original_get(client, key)

    with monkeypatch.context() as patch:
        patch.setattr(SessionClient, "get", get_with_backpressure)
        before = await run_case(case, "B", directory, provider=answer, extractor=extraction, phase="prepare")
    if busy_read == 1:
        assert before["stop_reason"] == "error"
        assert before["failure_stage"] == "memory_sync"
        assert not extraction.seen and not answer.seen
        return
    assert before["stop_reason"] == "awaiting_review"
    bundle = export_review(directory)
    assert "question" not in json.dumps(bundle) and len(bundle["candidates"]) == 4
    decisions = [{**{k: p[k] for k in ("id", "source", "payload")},
                  "decision": {"approve": True, "fact_key": key}}
                 for p,key in zip(bundle["candidates"][:2], ["alpha-color", "beta-color"])]
    rejected = bundle["candidates"][3]
    decisions.append({**{k: rejected[k] for k in ("id", "source", "payload")}, "decision": {"approve": False}})
    review = {"run_id": bundle["run_id"], "reviewer": "offline test", "review_kind": "test-script", "decisions": decisions}
    with pytest.raises(ValueError):
        apply_review(directory, {**review, "run_id": "different-db"})
    apply_review(directory, review)
    calls_before = len(answer.seen)
    # 新实例恢复同一运行；抽取 provider 若被调用会在计数中直接可见。
    reopened_answer = MultiFactProvider()
    after = await run_case(case, "B", directory, provider=reopened_answer, extractor=extraction, phase="resume")
    assert len(extraction.seen) == 1
    assert len(reopened_answer.seen) == 1 and calls_before >= 1
    prompt = json.dumps(reopened_answer.seen[0], ensure_ascii=False)
    assert ANSWER_GUIDANCE in prompt
    assert "Alpha is blue." in prompt and "Beta is green." in prompt
    assert "Gamma is amber." not in prompt and "Delta is red." not in prompt
    assert "Original assistant marker" not in prompt
    projection = " ".join(after["injected_memory_context"])
    assert "Alpha is blue." in projection and "Gamma is amber." not in projection and "Delta is red." not in projection
    assert len(after["retrieved_sources"]) == 2 and after["review_count"] == 3
    assert after["usage"]["total"]["calls"] == before["usage"]["total"]["calls"] + 1


@pytest.mark.asyncio
@pytest.mark.parametrize("date", ["2024/01/02 (Tue) 08:15", "unknown", None])
async def test_public_eval_resume_uses_question_body_and_historical_cutoff(tmp_path, date):
    """恢复使用原题检索，模型仍收到日期提示，已审核的未来来源按题本时点过滤。"""
    from learning.public_eval import apply_review, export_review

    case = {"id": "dated", "condition": "cross-session", "question": "What color is Alpha?",
            "sessions": [{"id": "source", "messages": [
                {"role": "user", "content": "Alpha is blue. | Question date labels the archive.",
                 "timestamp": "2024-01-02T08:15:00+00:00"},
                {"role": "user", "content": "Alpha is purple.",
                 "timestamp": "2024-01-02T08:16:00+00:00"},
            ]}]}
    if date is not None:
        case["question_date"] = date
    answer, extraction = MultiFactProvider(), MultiFactProvider(extract=True)
    directory = tmp_path / "run"
    prepared = await run_case(case, "B", directory, provider=answer, extractor=extraction, phase="prepare")
    assert prepared["stop_reason"] == "awaiting_review"
    bundle = export_review(directory)
    decisions = [{**{k: p[k] for k in ("id", "source", "payload")},
                  "decision": {"approve": True, "fact_key": f"record-{i}"}}
                 for i, p in enumerate(bundle["candidates"])]
    assert len(decisions) == 3
    apply_review(directory, {"run_id": bundle["run_id"], "reviewer": "offline test",
                             "review_kind": "test-script", "decisions": decisions})

    reopened = MultiFactProvider()
    result = await run_case(case, "B", directory, provider=reopened, extractor=extraction, phase="resume")
    assert result["completed"] and len(reopened.seen) == 1
    prompt = reopened.seen[0][-1]["content"]
    expected_question = f"Question date: {date}\n{case['question']}" if date else case["question"]
    assert expected_question in prompt
    projection = " ".join(result["injected_memory_context"])
    assert "Alpha is blue." in projection
    assert "Question date labels the archive." not in projection
    historical = date == "2024/01/02 (Tue) 08:15"
    assert ("Alpha is purple." in projection) == (not historical)
    assert len(result["retrieved_sources"]) == (1 if historical else 2)


@pytest.mark.asyncio
async def test_per_case_cost_and_budget_stop(tmp_path):
    from learning.memory_control import RunLedger
    ledger = RunLedger(15)
    provider = MultiFactProvider()
    case = {"id": "one", "condition": "same-session", "question": "color?", "sessions": [{"id": "s", "messages": [{"role": "user", "content": "Blue"}]}]}
    one = await run_case(case, "A", tmp_path / "one", provider=provider, ledger=ledger)
    two = await run_case({**case, "id": "two"}, "A", tmp_path / "two", provider=provider, ledger=ledger)
    # 第二题第一次调用跨越门槛，第三题在调用前停止；已发生段仍保留。
    three = await run_case({**case, "id": "three"}, "A", tmp_path / "three", provider=provider, ledger=ledger)
    assert one["usage"]["total"]["calls"] == two["usage"]["total"]["calls"] == 1
    assert three["stop_reason"] == "budget_stopped" and three["usage"]["total"]["calls"] == 0
    assert sum(r["usage"]["total"]["total_tokens"] for r in (one,two,three)) == ledger.summary()["total"]["total_tokens"] == 20


@pytest.mark.asyncio
async def test_score_command_has_no_execution(tmp_path, monkeypatch):
    import json
    from learning import public_eval
    def forbidden(*args, **kwargs):
        raise AssertionError("execution must not occur during scoring")
    monkeypatch.setattr(public_eval, "run_case", forbidden)
    monkeypatch.setattr(public_eval, "configured_langfuse", forbidden)
    rows = [{"case": "q", "group": "A", "mode": "model", "answer": "wrong"},
            {"case": "q", "group": "B", "mode": "model", "answer": "right"}]
    labels = [{**r, "correct": r["group"] == "B", "basis": "source checked"} for r in rows]
    for name, content in [("results", rows), ("labels", labels)]:
        (tmp_path / (name + ".json")).write_text(json.dumps(content), encoding="utf-8")
    await public_eval.main(["score", "--results", str(tmp_path / "results.json"), "--annotations", str(tmp_path / "labels.json"), "--output", str(tmp_path / "scores.json")])
    assert json.loads((tmp_path / "scores.json").read_text())["improved"] == 1


@pytest.mark.asyncio
async def test_scope_ids_and_readback_in_result(tmp_path):
    from contextlib import contextmanager
    requested = []
    active = []
    @contextmanager
    def scope(**kwargs):
        active.append(True)
        yield SimpleNamespace(trace_id="trace-current", id="span-current")
        active.pop()
    def get_many(**kwargs):
        # 根 span 已收件时，仍须按本阶段账本核对 Generation。
        requested.append(kwargs["trace_id"])
        root = SimpleNamespace(id="span-current", trace_id="trace-current", type="SPAN", level="DEFAULT")
        return SimpleNamespace(data=[root], meta=SimpleNamespace(cursor=None))

    client = SimpleNamespace(start_as_current_observation=scope, flush=lambda: None,
        api=SimpleNamespace(observations=SimpleNamespace(get_many=get_many)))
    class ScopedProvider(MultiFactProvider):
        async def chat(self, *args, **kwargs):
            assert active
            return await super().chat(*args, **kwargs)
    case = {"id": "scoped", "condition": "same-session", "question": "color?", "sessions": [{"id": "s", "messages": [{"role": "user", "content": "Blue"}]}]}
    row = await run_case(case, "A", tmp_path / "scoped", provider=ScopedProvider(), langfuse_client=client)
    assert row["trace_id"] == "trace-current" and row["observation_id"] == "span-current"
    assert requested == ["trace-current"]
    readback = row["langfuse"][0]["readback"]
    assert readback["platform_received"]
    assert readback["ledger_calls"] == 1 and readback["generation_observations"] == 0
    assert not readback["generation_count_matches"]


@pytest.mark.asyncio
async def test_cli_resume_keeps_batch_budget(tmp_path, monkeypatch):
    import json
    from learning import public_eval
    case = {"id": "budget-resume", "condition": "same-session", "question": "color?",
            "sessions": [{"id": "s", "messages": [{"role": "user", "content": "Alpha is blue."}]}]}
    monkeypatch.setattr(public_eval, "load_cases", lambda path: ([case], []))
    batch = tmp_path / "batch"
    await public_eval.main(["prepare", "--data", str(tmp_path), "--output", str(batch), "--cases", case["id"], "--total-token-budget", "1"])
    before = json.loads((batch / "summary.json").read_text())
    assert before["usage"]["total"]["calls"] == 1
    assert json.loads((batch / "budget-resumeB" / "run.json").read_text())["phase"] == "awaiting_review"
    # 新命令从各题 run.json 恢复先前抽取账，不会因为关进程而让 A 获得新额度。
    await public_eval.main(["resume", "--output", str(batch)])
    after = json.loads((batch / "summary.json").read_text())
    rows = json.loads((batch / "results.json").read_text())
    assert rows[0]["stop_reason"] == "budget_stopped"
    assert after["usage"]["total"]["calls"] == before["usage"]["total"]["calls"]


@pytest.mark.parametrize("mode", ["disabled", "missing_config", "sdk_unavailable", "init_error", "ready"])
def test_langfuse_configuration_contract(monkeypatch, mode):
    """合成配置验证显式目标和有限原因；失败路径绝不构造网络客户端。"""
    import builtins
    import os
    import sys
    from learning import public_eval
    for key in list(os.environ):
        if key.startswith("LANGFUSE_"):
            monkeypatch.delenv(key)
    values = {"LANGFUSE_BASE_URL": "https://eval.invalid", "LANGFUSE_PUBLIC_KEY": "synthetic-public",
              "LANGFUSE_SECRET_KEY": "synthetic-secret"}
    for key, value in values.items():
        monkeypatch.setenv(key, value)
    if mode == "missing_config":
        monkeypatch.delenv("LANGFUSE_BASE_URL")
    constructed, imported = [], []
    client = object()
    def construct(**kwargs):
        constructed.append(kwargs)
        if mode == "init_error":
            raise RuntimeError("private SDK exception must not be exported")
        return client
    original_import = builtins.__import__
    def tracked_import(name, *args, **kwargs):
        if name == "langfuse":
            imported.append(name)
            if mode == "sdk_unavailable":
                raise ImportError("SDK absent")
        return original_import(name, *args, **kwargs)
    monkeypatch.setitem(sys.modules, "langfuse", SimpleNamespace(Langfuse=construct))
    monkeypatch.setattr(builtins, "__import__", tracked_import)
    actual, status = public_eval.configured_langfuse(mode != "disabled")
    assert status == ({"status": "missing_config", "missing_fields": ["LANGFUSE_BASE_URL"]}
                      if mode == "missing_config" else {"status": mode})
    assert actual is (client if mode == "ready" else None)
    assert bool(imported) == (mode not in {"disabled", "missing_config"})
    assert constructed == ([{"base_url": values["LANGFUSE_BASE_URL"], "public_key": values["LANGFUSE_PUBLIC_KEY"],
                             "secret_key": values["LANGFUSE_SECRET_KEY"]}] if mode in {"ready", "init_error"} else [])


@pytest.mark.asyncio
@pytest.mark.parametrize("phase", ["prepare", "run"])
async def test_cli_selected_grading_reference_isolated(tmp_path, monkeypatch, phase):
    """评分材料只在批次根部导出；真实运行、候选审核及恢复不消费它。"""
    import json
    from learning import public_eval
    case = {"id": "q:same-session", "condition": "same-session", "question": "color?",
            "sessions": [{"id": "source", "messages": [{"role": "user", "content": "Alpha is blue."}]}]}
    gold = {"id": case["id"], "source_question_id": "q", "answer": "GRADING_ONLY_PRIVATE_MARKER", "sources": ["source"]}
    monkeypatch.setattr(public_eval, "load_cases", lambda path: ([case, {**case, "id": "unselected"}],
        [gold, {**gold, "id": "unselected"}, {**gold, "id": "holdout"}]))
    answer, extraction = MultiFactProvider(), MultiFactProvider(extract=True)
    monkeypatch.setattr(public_eval, "RehearsalProvider", lambda *args, **kwargs: answer)
    monkeypatch.setattr(public_eval, "ControlProvider", lambda **kwargs: extraction)
    batch = tmp_path / "batch"
    await public_eval.main([phase, "--data", str(tmp_path), "--output", str(batch), "--cases", case["id"]])
    reference = batch / "grading-only.json"
    assert json.loads(reference.read_text(encoding="utf-8")) == [gold]
    assert len(json.loads((batch / "batch.json").read_text())["entries"]) == 2
    assert public_eval.export_review(batch / "q_same-sessionB")["candidates"]
    if phase == "prepare":
        # 字节保持可检测重写；恢复不能再加载题本或重建评分参考。
        reference.write_text("\n" + reference.read_text(encoding="utf-8"), encoding="utf-8")
        before = reference.read_bytes()
        def forbidden(*args):
            raise AssertionError("resume must not reload source data")
        monkeypatch.setattr(public_eval, "load_cases", forbidden)
        monkeypatch.setattr(public_eval, "prepare_data", forbidden)
        await public_eval.main(["resume", "--output", str(batch)])
        assert reference.read_bytes() == before
    assert "GRADING_ONLY_PRIVATE_MARKER" not in json.dumps(answer.seen + extraction.seen)
    assert "GRADING_ONLY_PRIVATE_MARKER" not in json.dumps(public_eval.export_review(batch / "q_same-sessionB"))
    for path in batch.rglob("*"):
        if path.is_file() and path != reference:
            assert b"GRADING_ONLY_PRIVATE_MARKER" not in path.read_bytes(), path
    rows = json.loads((batch / "results.json").read_text(encoding="utf-8"))
    assert all(r["langfuse"][0]["configuration"] == {"status": "disabled"} for r in rows)


@pytest.mark.asyncio
@pytest.mark.parametrize("enabled", [False, True])
async def test_cli_tool_grading_reference_empty(tmp_path, monkeypatch, enabled):
    """确定性工具评分没有自然语言参考，仍导出明确的空列表。"""
    import json
    from learning import public_eval
    case = {"id": "tool", "condition": "multi-step", "question": "Move the report"}
    monkeypatch.setattr(public_eval, "load_cases", lambda path: ([case], [{"id": "other", "answer": "excluded"}]))
    fields = ["LANGFUSE_BASE_URL", "LANGFUSE_PUBLIC_KEY", "LANGFUSE_SECRET_KEY"]
    for key in fields:
        monkeypatch.delenv(key, raising=False)
    batch = tmp_path / "batch"
    await public_eval.main(["run", "--data", str(tmp_path), "--output", str(batch), "--cases", "tool"]
                           + (["--langfuse"] if enabled else []))
    assert json.loads((batch / "grading-only.json").read_text()) == []
    row = json.loads((batch / "results.json").read_text())[0]
    assert row["tool_score"]["correct"]
    assert row["langfuse"][0]["configuration"] == ({"status": "missing_config", "missing_fields": fields}
                                                   if enabled else {"status": "disabled"})


@pytest.mark.asyncio
async def test_default_unit_and_virtual_paths(tmp_path):
    """旧真实调用的默认单位、绝对路径和错误恢复均按业务语义判定。"""
    from learning.public_eval import LocalTool, score_tools
    schema = {"type": "object", "properties": {"base": {"type": "number"}, "height": {"type": "number"}, "unit": {"type": "string"}}, "required": ["base", "height"]}
    definitions = [{"function": {"name": "calculate_triangle_area", "parameters": schema}}]
    for extra, expected in [({}, True), ({"unit": "units"}, True), ({"unit": "cm"}, False), ({"base": 11}, False), ({"height": 6}, False)]:
        args = {"base": 10, "height": 5, **extra}
        calls = [{"schema_delivered": True, "output": {"name": "calculate_triangle_area", "arguments": args}}]
        assert score_tools({"condition": "schema"}, {"area": 25}, calls, definitions)["correct"] is expected
    wrong_tool = [{"schema_delivered": True, "output": {"name": "other", "arguments": {"base": 10, "height": 5}}}]
    assert not score_tools({"condition": "schema"}, {"area": 25}, wrong_tool, definitions)["correct"]
    assert not score_tools({"condition": "schema"}, {"area": 24}, calls, definitions)["final_state"]
    state = {"directories": ["document"], "files": {"document/final_report.pdf": "report"}}
    mkdir = LocalTool("mkdir", "", {}, state, tmp_path)
    mv = LocalTool("mv", "", {}, state, tmp_path)
    assert await mkdir.execute(path=str(tmp_path / "document/temp")) == "created"
    assert "outside" in await mkdir.execute(path="../outside")
    assert "directory" in await mv.execute(source="document/final_report.pdf", destination="document/temp/final_report.pdf")
    assert "missing" in await mv.execute(source="document/missing.pdf", destination="document/temp")
    assert await mv.execute(source=str(tmp_path / "document/final_report.pdf"), destination="document/temp") == "moved"
    assert state["files"] == {"document/temp/final_report.pdf": "report"}
    definitions = [{"function": {"name": name, "parameters": {"type": "object"}}} for name in ("mkdir", "mv")]
    # schema 结构检查使用实际送入工具的参数，规范化拒绝记录不是模型输出。
    outputs = [{"name": "mkdir", "arguments": {"path": "document/temp"}},
               {"name": "mkdir", "arguments": {"path": "../outside"}},
               {"name": "mv", "arguments": {"source": "document/final_report.pdf", "destination": "document/temp/final_report.pdf"}},
               {"name": "mv", "arguments": {"source": "document/missing.pdf", "destination": "document/temp"}},
               {"name": "mv", "arguments": {"source": "document/final_report.pdf", "destination": "document/temp"}}]
    calls = [{"schema_delivered": True, "output": o} for o in outputs]
    score = score_tools({"condition": "multi-step"}, state, calls, definitions)
    assert score["final_state"] and not score["selection_and_arguments"]
    assert score["logical_execution"] == {"success": 2, "failure": 2, "denied": 1,
        "cancelled": 0, "unknown": 0, "denominator": 5, "success_rate": 0.4}
    # 独立保留正确重试轨迹，最终文件缺失仍不能通过任务验收。
    state["operations"] = [state["operations"][0], state["operations"][0], state["operations"][-1]]
    assert score_tools({"condition": "multi-step"}, state, calls, definitions)["correct"]
    state["files"] = {"document/final_report.pdf": "report"}
    assert not score_tools({"condition": "multi-step"}, state, calls, definitions)["correct"]


@pytest.mark.asyncio
async def test_probe_distinguishes_finalization_from_missing_schema():
    """无工具收尾合法，但普通工具阶段漏传 schema 仍可观察。"""
    from learning.public_eval import ToolProbeProvider
    from learning.memory_control import RunLedger
    from nanobot.utils.runtime import build_budget_exhausted_finalization_message
    probe = ToolProbeProvider(ControlProvider(), RunLedger(None), [])
    probe.expected_schema = [{"function": {"name": "mkdir"}}]
    await probe.chat(messages=[build_budget_exhausted_finalization_message()], tools=None)
    assert probe.tool_observations == []
    await probe.chat(messages=[{"role": "user", "content": "move file"}], tools=None)
    assert probe.tool_observations == [{"schema_delivered": False}]


@pytest.mark.asyncio
async def test_extraction_limit_resume_and_truncation(tmp_path):
    """独立抽取上限进入真实调用及恢复条件，截断保留明确停止类别。"""
    import json
    from nanobot.providers.base import LLMResponse
    from nanobot.llm_usage.types import LLMUsage
    class Truncated(MultiFactProvider):
        async def chat(self, messages, **kwargs):
            self.seen.append(kwargs)
            return LLMResponse(content="{", finish_reason="length", usage=LLMUsage.reported(input_tokens=3, output_tokens=4))
    case = {"id": "limit", "condition": "same-session", "question": "color?", "sessions": [{"id": "s", "messages": [{"role": "user", "content": "Blue"}]}]}
    extraction = Truncated()
    row = await run_case(case, "B", tmp_path / "bad", provider=MultiFactProvider(), extractor=extraction, phase="prepare", extraction_max_tokens=4096)
    assert extraction.seen[0]["max_tokens"] == 4096
    assert row["failure_stage"] == "extraction_truncated" and row["answer"] is None
    assert json.loads((tmp_path / "bad/run.json").read_text())["phase"] == "stopped"
    await run_case(case, "B", tmp_path / "good", provider=MultiFactProvider(), extractor=MultiFactProvider(extract=True), phase="prepare", extraction_max_tokens=4096)
    with pytest.raises(ValueError, match="configuration"):
        await run_case(case, "B", tmp_path / "good", provider=MultiFactProvider(), extractor=MultiFactProvider(extract=True), phase="resume")


@pytest.mark.asyncio
async def test_outside_attempt_is_not_erased_by_successful_recovery(tmp_path):
    """结构合法的越界尝试必须判语义失败，即使后续正确完成移动。"""
    from learning.public_eval import LocalTool, score_tools
    state = {"directories": ["document"], "files": {"document/final_report.pdf": "report"}}
    outputs = [{"name": "mkdir", "arguments": {"path": "../outside"}},
               {"name": "mkdir", "arguments": {"path": "document/temp"}},
               {"name": "mv", "arguments": {"source": "document/final_report.pdf", "destination": "document/temp"}}]
    results = [await LocalTool(o["name"], "", {}, state, tmp_path).execute(**o["arguments"]) for o in outputs]
    definitions = [{"function": {"name": name, "parameters": {"type": "object", "properties": {key: {"type": "string"} for key in keys}, "required": keys}}}
                   for name, keys in [("mkdir", ["path"]), ("mv", ["source", "destination"])]]
    score = score_tools({"condition": "multi-step"}, state, [{"schema_delivered": True, "output": o} for o in outputs], definitions)
    assert results == ["Error: path outside workspace", "created", "moved"]
    assert score == {"schema_delivered": True, "structure": True, "selection_and_arguments": False,
                     "logical_execution": {"success": 2, "failure": 0, "denied": 1,
                         "cancelled": 0, "unknown": 0, "denominator": 3, "success_rate": 2/3},
                     "final_state": True, "correct": False, "failure_stage": "schema/parameters"}


def test_local_langfuse_query_client_is_direct(monkeypatch):
    """本地查询客户端显式直连，不修改 Provider 客户端或全局代理。"""
    import sys
    import httpx
    from learning.public_eval import configured_langfuse
    for key, value in {"LANGFUSE_BASE_URL": "http://127.0.0.1:3000", "LANGFUSE_PUBLIC_KEY": "synthetic", "LANGFUSE_SECRET_KEY": "synthetic"}.items():
        monkeypatch.setenv(key, value)
    transport = object()
    observed = []
    monkeypatch.setattr(httpx, "Client", lambda **kwargs: observed.append(kwargs) or transport)
    monkeypatch.setitem(sys.modules, "langfuse", SimpleNamespace(Langfuse=lambda **kwargs: SimpleNamespace()))
    monkeypatch.setitem(sys.modules, "langfuse.api", SimpleNamespace(LangfuseAPI=lambda **kwargs: observed.append(kwargs) or object()))
    assert configured_langfuse(True)[1] == {"status": "ready"}
    assert observed[0] == {"trust_env": False, "timeout": 5}
    assert observed[1]["httpx_client"] is transport


def test_fixed_cases_keep_complete_history_and_grading_separate(tmp_path):
    """完整会话、日期及替代来源属于各自边界，标签不回填执行输入。"""
    import json
    from learning.public_eval import load_cases, DEBUG_IDS, HOLDOUT_IDS, GRADING_PROTOCOL
    rows = []
    for qid in DEBUG_IDS + HOLDOUT_IDS:
        rows.append({"question_id": qid, "question_type": "single-session-user", "question": "question", "answer": "PRIVATE_GOLD",
            "question_date": "2023/05/30 (Tue) 08:15", "answer_session_ids": [qid + "1"],
            "haystack_dates": ["2023/05/21 (Sun) 13:46", "2023/05/21 (Sun) 12:44"],
            "haystack_session_ids": [qid + "2", qid + "1"],
            "haystack_sessions": [[{"role": "user", "content": "later", "has_answer": True}],
                [{"role": "user", "content": "earlier", "has_answer": True},
                 {"role": "assistant", "content": "complete assistant", "has_answer": False}]]})
    (tmp_path / "oracle.json").write_text(json.dumps(rows))
    (tmp_path / "BFCL_v4_simple_python.json").write_text(json.dumps({"id": "tool", "question": [[{"content": "q"}]], "function": [{}]}))
    (tmp_path / "BFCL_v4_multi_turn_base.json").write_text(json.dumps({"id": "multi", "question": [[{"content": "q"}]]}))
    cases, gold = load_cases(tmp_path)
    selected = next(c for c in cases if c["id"] == "e831120c:cross-session")
    assert [s["id"] for s in selected["sessions"]] == ["e831120c1", "e831120c2"]
    assert [m["content"] for m in selected["sessions"][0]["messages"]] == ["earlier", "complete assistant"]
    assert selected["sessions"][0]["messages"][0]["timestamp"] == "2023-05-21T12:44:00+00:00"
    assert selected["question_date"] == "2023/05/30 (Tue) 08:15"
    serialized = json.dumps(cases)
    assert all(marker not in serialized for marker in ("has_answer", "PRIVATE_GOLD", "required_facts", "rubric"))
    assert next(g for g in gold if g["id"] == selected["id"])["required_facts"] == GRADING_PROTOCOL["e831120c"]["required_facts"]
