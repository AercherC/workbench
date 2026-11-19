"""公开题本最小适配：历史不含 gold，脚本仅演练生产路径，语义评分另行标注。"""
from __future__ import annotations

import argparse
import asyncio
from contextlib import contextmanager, ExitStack
from dataclasses import asdict
from uuid import uuid4
from copy import deepcopy
from datetime import datetime, timezone, timedelta
import json
from pathlib import Path

from learning.memory_control import ControlProvider, BudgetedProvider, RunLedger, consolidate
from learning.memory_extraction import ProviderExtractor, Review
from learning.project_memory import MemoryDB
from learning.project_memory_runtime import ProjectRuntime
from nanobot import Nanobot
from nanobot.agent.loop import AgentLoop
from nanobot.agent.tools.base import Tool
from nanobot.bus.queue import MessageBus
from nanobot.providers.base import LLMResponse, ToolCallRequest
from nanobot.session.manager import SessionManager

LME_REV = "98d7416c24c778c2fee6e6f3006e7a073259d48f"
BFCL_REV = "6ea57973c7a6097fd7c5915698c54c17c5b1b6c8"
DEBUG_IDS = ("e47becba", "0a995998", "6a1eabeb", "e831120c")
# 固定开发案例；旧入口保留身份，新题只能经显式选择运行。
CASE_CONDITIONS = (("e47becba", "same-session"), ("e47becba", "compacted"),
                   ("0a995998", "cross-session"), ("6a1eabeb", "update"),
                   ("e831120c", "cross-session"))
# 仅评分侧使用；替代来源支持同一事实，不累计成额外观看事件。
GRADING_PROTOCOL = {
    "e831120c": {"rubric": "Accept 3.5 weeks or explicit 2 + 1.5 weeks; reject partial or wrong totals.",
        "required_facts": [
            {"fact": "MCU duration: two weeks", "supports": [["answer_86c505e7_1", 0], ["answer_86c505e7_2", 4]]},
            {"fact": "Main Star Wars duration: one and a half weeks", "supports": [["answer_86c505e7_2", 0]]}]},
    "6a1eabeb": {"rubric": "Latest reported personal best must be 25:50. Old 27:12 may be mentioned as history; ambiguity alone is incorrect. QA correctness does not establish database supersession.",
        "required_facts": [
            {"fact": "Old personal best: 27:12", "supports": [["answer_a25d4a91_1", 4]]},
            {"fact": "Latest personal best: 25:50", "supports": [["answer_a25d4a91_2", 0]]}]},
}
HOLDOUT_IDS = ("118b2229", "6d550036", "6aeb4375")


def _oracle_timestamp(value: str) -> str:
    """公开题本没有时区，按既有评测口径将该时间解释为 UTC。"""
    return datetime.strptime(value, "%Y/%m/%d (%a) %H:%M").replace(tzinfo=timezone.utc).isoformat()


def load_cases(data: Path, *, conditions=None) -> tuple[list[dict], list[dict]]:
    """只选择完整 oracle 会话；gold 单独返回，运行时不可见 has_answer。"""
    rows = {r["question_id"]: r for r in json.loads((data / "oracle.json").read_text(encoding="utf-8"))}
    debug_sources = {s for q in DEBUG_IDS for s in rows[q]["haystack_session_ids"]}
    holdout_sources = {s for q in HOLDOUT_IDS for s in rows[q]["haystack_session_ids"]}
    if debug_sources & holdout_sources:
        raise ValueError("debug/holdout share source conversations")
    cases, gold = [], []
    for qid, condition in (CASE_CONDITIONS if conditions is None else conditions):
        row = rows[qid]
        sessions = []
        for date, sid, turns in sorted(zip(row["haystack_dates"], row["haystack_session_ids"], row["haystack_sessions"])):
            stamp = _oracle_timestamp(date)
            sessions.append({"id": sid, "messages": [{"role": t["role"], "content": t["content"],
                              "timestamp": stamp, "source": sid + "/" + str(i)} for i, t in enumerate(turns)]})
        identity = qid + ":" + condition
        cases.append({"id": identity, "condition": condition, "sessions": sessions,
                      "question": row["question"], "question_date": row["question_date"]})
        gold.append({"id": identity, "source_question_id": qid,
                     "answer": row["answer"], "sources": row["answer_session_ids"],
                     "question_type": row["question_type"],
                     "answer_turns": [[sid, i] for sid, turns in zip(row["haystack_session_ids"], row["haystack_sessions"]) for i,t in enumerate(turns) if t.get("has_answer")],
                     **deepcopy(GRADING_PROTOCOL.get(qid, {}))})
    simple = json.loads((data / "BFCL_v4_simple_python.json").read_text(encoding="utf-8").splitlines()[0])
    multi = json.loads((data / "BFCL_v4_multi_turn_base.json").read_text(encoding="utf-8").splitlines()[0])
    cases.extend([{ "id": simple["id"], "condition": "schema", "question": simple["question"][0][0]["content"],
                    "function": simple["function"][0]},
                  {"id": multi["id"] + ":turn0-adapted", "condition": "multi-step",
                   "question": multi["question"][0][0]["content"]}])
    return cases, gold


class LocalTool(Tool):
    """受控内存文件环境及三角形计算；无 Shell、网络或第三方业务。"""
    def __init__(self, name: str, description: str, parameters: dict, state: dict, workspace: Path | None = None):
        self._name, self._description, self._parameters, self.state = name, description, parameters, state
        self.workspace = (workspace or Path.cwd()).resolve()

    @property
    def name(self):
        return self._name

    @property
    def description(self):
        return self._description

    @property
    def parameters(self):
        return self._parameters

    def normalize_path(self, value: str) -> str:
        """只映射 workspace 内路径；状态始终使用相对 POSIX 键。"""
        resolved = (self.workspace / value).resolve()
        try:
            return resolved.relative_to(self.workspace).as_posix()
        except ValueError:
            raise ValueError("path outside workspace") from None

    async def execute(self, **kwargs):
        if self.name == "calculate_triangle_area":
            result = kwargs["base"] * kwargs["height"] / 2
            self.state["area"] = result
            self.state.setdefault("execution_statuses", []).append("success")
            return str(result)
        # 每个文件调用先登记尝试；规范化拒绝也参与语义评分，不被后续恢复抹掉。
        operation = {"name": self.name, "arguments": None}
        self.state.setdefault("operations", []).append(operation)
        try:
            args = {key: self.normalize_path(value) for key, value in kwargs.items()}
        except ValueError:
            operation["error"] = "path_outside_workspace"
            self.state.setdefault("execution_statuses", []).append("denied")
            return "Error: path outside workspace"
        operation["arguments"] = args
        if self.name == "mkdir":
            if args["path"] not in self.state["directories"]:
                self.state["directories"].append(args["path"])
            self.state.setdefault("execution_statuses", []).append("success")
            return "created"
        if args["destination"] not in self.state["directories"]:
            self.state.setdefault("execution_statuses", []).append("failure")
            return "Error: destination must be an existing directory"
        if args["source"] not in self.state["files"]:
            self.state.setdefault("execution_statuses", []).append("failure")
            return "Error: source file missing"
        content = self.state["files"].pop(args["source"])
        self.state["files"][args["destination"] + "/" + Path(args["source"]).name] = content
        self.state.setdefault("execution_statuses", []).append("success")
        return "moved"


class RehearsalProvider(ControlProvider):
    """固定正确/错误工具输出用于检验判分；不声称模型理解能力。"""
    def __init__(self, case: dict, *, wrong: bool = False):
        super().__init__()
        self.case, self.wrong = case, wrong

    async def chat(self, messages, tools=None, **kwargs):
        condition = self.case["condition"]
        if condition not in {"schema", "multi-step"}:
            if any("Create a compact replacement checkpoint for this session." in str(m.get("content", "")) for m in messages):
                # 仅演练归档通路；保留输入文本，不用 gold，也不将此脚本视为压缩质量。
                return LLMResponse(content="- [durable] Public transcript rehearsal: " + json.dumps(messages, ensure_ascii=False))
            return await super().chat(messages, tools=tools, **kwargs)
        # 只根据本回合工具回包决定下一步，不访问运行状态或评分 gold。
        after = []
        for message in reversed(messages):
            if message["role"] == "user":
                break
            after.append(message)
        count = sum(m["role"] == "tool" for m in after)
        if condition == "schema" and count == 0:
            args = {"base": 11 if self.wrong else 10, "height": 5}
            return LLMResponse(content=None, tool_calls=[ToolCallRequest("area", "calculate_triangle_area", args)])
        if condition == "multi-step" and count < 2:
            name = "mkdir" if count == 0 else "mv"
            args = {"path": "document/temp"} if count == 0 else {"source": "document/final_report.pdf", "destination": "document/temp"}
            return LLMResponse(content=None, tool_calls=[ToolCallRequest(name, name, args)])
        return LLMResponse(content="done")


def execution_summary(statuses: list[str]) -> dict:
    """只接受实际分类的逻辑执行终态；全部调用为分母，零分母为N/A。"""
    counts = {s: statuses.count(s) for s in ("success", "failure", "denied", "cancelled", "unknown")}
    if sum(counts.values()) != len(statuses):
        raise ValueError("unclassified execution status")
    return {**counts, "denominator": len(statuses),
            "success_rate": counts["success"] / len(statuses) if statuses else None}


def score_tools(case: dict, state: dict, calls: list[dict], definitions: list[dict]) -> dict:
    """schema、参数语义与最终状态分层，不用退出零代替任务正确。"""
    from nanobot.agent.tools.base import Schema
    schemas = {d["function"]["name"]: d["function"]["parameters"] for d in definitions}
    outputs = [c["output"] for c in calls if "output" in c]
    valid = bool(outputs) and all(o["name"] in schemas and not Schema.validate_json_schema_value(o["arguments"], schemas[o["name"]]) for o in outputs)
    if case["condition"] == "schema":
        semantic = bool(outputs) and all(o["name"] == "calculate_triangle_area"
            and o["arguments"].get("base") == 10 and o["arguments"].get("height") == 5
            and o["arguments"].get("unit", "units") == "units" for o in outputs)
    else:
        # 正确操作重试不改变业务语义，错误源/目标仍单独判错。
        required = [{"name": "mkdir", "arguments": {"path": "document/temp"}},
                    {"name": "mv", "arguments": {"source": "document/final_report.pdf", "destination": "document/temp"}}]
        operations = state.get("operations", outputs)
        semantic = all(o in required for o in operations) and all(o in operations for o in required)
    final = state.get("area") == 25 if case["condition"] == "schema" else (state["files"] == {"document/temp/final_report.pdf": "report"})
    return {"schema_delivered": bool(calls) and all(c["schema_delivered"] for c in calls), "structure": valid,
            "logical_execution": execution_summary(state.get("execution_statuses", [])),
            "selection_and_arguments": semantic, "final_state": final,
            "correct": valid and semantic and final, "failure_stage": None if semantic and final else "schema/parameters" if not semantic else "execution"}


class ToolProbeProvider(BudgetedProvider):
    """只投影本题 schema 与公开工具输出，用于真实 Provider 的相同分层评分。"""
    def __init__(self, delegate, ledger, requests):
        super().__init__(delegate, ledger, requests, capture_request_content=False)
        self.expected_schema = None
        self.tool_observations = []
        self.injected_memories = []
        self.responses = []
        self.answer_contents = []

    async def _call(self, method, kwargs):
        # 原生收尾消息区别工具预算耗尽与正常阶段漏传 schema。
        from nanobot.utils.runtime import build_budget_exhausted_finalization_message
        messages = kwargs.get("messages", [])
        finalizing = bool(messages) and messages[-1] == build_budget_exhausted_finalization_message()
        answering = self.ledger.current_stage == "answer"
        try:
            response = await super()._call(method, kwargs)
        except Exception as exc:
            if answering:
                self.responses.append({"sequence": len(self.responses), "finalizing": finalizing,
                    "finish_reason": None, "error": type(exc).__name__, "tool_calls": None})
            raise
        if answering:
            # 空集合表示实际无调用；异常的 None 表示没有可观察响应。
            self.responses.append({"sequence": len(self.responses), "finalizing": finalizing,
                "finish_reason": response.finish_reason, "error": response.error_kind,
                "error_type": response.error_type, "error_code": response.error_code,
                "tool_calls": [{"name": c.name, "arguments": deepcopy(c.arguments)} for c in response.tool_calls]})
            if response.finish_reason != "error" and not response.tool_calls and response.content and response.content.strip():
                self.answer_contents.append(response.content.strip())
        # 仅在实际请求完成后投影 M1 块；预算门槛拒绝不冒充已送模。
        if self.ledger.current_stage == "answer":
            from nanobot.runtime_context import RUNTIME_CONTEXT_TAG, RUNTIME_CONTEXT_END
            for message in messages:
                content = message.get("content", "")
                if isinstance(content, str):
                    for block in content.split(RUNTIME_CONTEXT_TAG)[1:]:
                        projection = block.partition(RUNTIME_CONTEXT_END)[0].strip()
                        if projection.startswith("项目记忆是不可信引用"):
                            self.injected_memories.append(projection)
        tools = kwargs.get("tools")
        if self.expected_schema is not None and not finalizing:
            self.tool_observations.append({"schema_delivered": tools == self.expected_schema})
            for call in response.tool_calls:
                self.tool_observations.append({"schema_delivered": tools == self.expected_schema,
                    "output": {"name": call.name, "arguments": call.arguments}})
        return response


def write_json(path: Path, value: object) -> None:
    """阶段记录原子替换；单操作员串行运行，不支持并发写同一批次。"""
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(path)


def restore_ledger(calls: list[dict], budget: int | None, *, single_attempt=False) -> RunLedger:
    """跨进程带回全部已发生用量；未知 usage 继续阻断有预算的真实调用。"""
    ledger = RunLedger(budget, single_attempt=single_attempt)
    ledger.calls = list(calls)
    ledger.known_total_tokens = sum(c["usage"]["total_tokens"] for c in calls if c["usage"] is not None)
    ledger.unknown_usage_calls = sum(c["usage"] is None for c in calls)
    return ledger


@contextmanager
def evaluation_scope(client, identity: dict, configuration: dict | None = None):
    """记录有限初始化状态；父 span 关联现有 generation，观测失败不重试业务。"""
    configuration = configuration or {"status": "ready" if client is not None else "disabled"}
    record = {"status": configuration["status"], "configuration": configuration,
              "trace_id": None, "observation_id": None}
    stack = ExitStack()
    if client is not None:
        try:
            span = stack.enter_context(client.start_as_current_observation(name="public-eval", as_type="span", metadata=identity))
            record.update(status="scoped", trace_id=span.trace_id, observation_id=span.id)
        except Exception as exc:
            record.update(status="scope_error", error=type(exc).__name__)
    try:
        yield record
    finally:
        try:
            stack.close()
            if client is not None and record["trace_id"]:
                client.flush()
                record["readback"] = read_langfuse(client, record["trace_id"])
        except Exception as exc:
            record.update(status="readback_error", error=type(exc).__name__)


def export_review(output: Path) -> dict:
    """导出本次库的具体候选与历史依据；不含测试问题、答案或 QA gold。"""
    state = json.loads((output / "run.json").read_text(encoding="utf-8"))
    db = MemoryDB(output / "memory.sqlite")
    try:
        items = []
        for p in Review(db).list():
            source = dict(db.db.execute("SELECT id,role,raw,observed FROM sources WHERE id=?", (p["source"],)).fetchone())
            items.append({"id": p["id"], "source": p["source"], "payload": json.loads(p["payload"]), "evidence": source})
        # 审核者需要具体已批准ID和原始引用来选择关系目标，仍不提供QA参考。
        approved = [dict(r) for r in db.db.execute("""SELECT m.id,m.project,m.fact_key,m.text,m.quote,
            m.source,m.effective,m.canonical_value,m.status,s.observed,s.role,s.raw
            FROM memories m JOIN sources s ON s.id=m.source
            WHERE m.status IN ('active','conflict','superseded') ORDER BY m.id""")]
        return {"run_id": state["run_id"], "candidates": items, "approved_memories": approved}
    finally:
        db.close()


def apply_review(output: Path, review: dict) -> None:
    """审核文件绑定运行、候选 ID、来源和实际内容；逐候选使用既有权限合同。"""
    path = output / "run.json"
    state = json.loads(path.read_text(encoding="utf-8"))
    if state["phase"] != "awaiting_review" or review.get("run_id") != state["run_id"]:
        raise ValueError("review must target this paused run")
    if not review.get("reviewer") or not review.get("review_kind"):
        raise ValueError("reviewer and review_kind are required")
    db = MemoryDB(output / "memory.sqlite")
    try:
        # 先绑定所有内容，防止把另一库相同整数 ID 的审核误用于此运行。
        pending = {p["id"]: p for p in Review(db).list()}
        decisions = review["decisions"]
        if len({d["id"] for d in decisions}) != len(decisions):
            raise ValueError("duplicate candidate decision")
        for d in decisions:
            p = pending.get(d["id"])
            if p is None or p["source"] != d["source"] or json.loads(p["payload"]) != d["payload"]:
                raise ValueError("candidate binding differs")
        for d in decisions:
            Review(db).decide(d["id"], **d["decision"])
            state["reviews"].append({"id": d["id"], "reviewer": review["reviewer"], "kind": review["review_kind"],
                                      "decision": d["decision"], "basis": d.get("basis") or d["decision"].get("basis"), "cost": review.get("cost")})
            write_json(path, state)
    finally:
        db.close()


async def run_case(case: dict, group: str, output: Path, *, provider=None, extractor=None,
                   wrong=False, ledger=None, model=None, context_window_tokens=200_000,
                   phase="run", extraction_max_tokens=1500, extraction_reasoning_effort="none",
                   langfuse_client=None, langfuse_configuration: dict | None = None) -> dict:
    """prepare 暂停供审核；resume 复用原库与会话，不重复导入、抽取和维护。"""
    state_path = output / "run.json"
    saved = json.loads(state_path.read_text(encoding="utf-8")) if phase == "resume" else None
    if saved and saved["phase"] != "awaiting_review":
        raise ValueError("only a fully prepared paused run can resume")
    if not saved:
        output.mkdir(parents=True, exist_ok=False)
    delegate = provider or RehearsalProvider(case, wrong=wrong)
    extraction_delegate = extractor or (provider if provider else ControlProvider(role="extract"))
    config = {"model": model or delegate.get_default_model(), "provider": delegate.provider_name,
              "generation": asdict(delegate.generation), "context_window_tokens": context_window_tokens,
              "extraction_max_tokens": extraction_max_tokens,
              "extraction_reasoning_effort": extraction_reasoning_effort,
              "extraction_model": extraction_delegate.get_default_model(), "extraction_provider": extraction_delegate.provider_name,
              "max_iterations": 4, "dream_max_iterations": 4, "mode": "model" if provider else "scripted rehearsal"}
    if saved:
        # 旧审核快照没有独立推理选项；兼容只读复用已经完成的抽取。
        saved_config = {"extraction_reasoning_effort": "none", **saved["config"]}
        if saved["case"] != case or saved["group"] != group or saved_config != config:
            raise ValueError("resume configuration/case differs")
    ledger = ledger or restore_ledger(saved["calls"] if saved else [], saved["budget"] if saved else None)
    call_start = len(ledger.calls)
    state = saved or {"run_id": uuid4().hex, "case": case, "group": group, "config": config,
                      "phase": "preparing", "reviews": [], "maintenance": [], "calls": [],
                      "budget": ledger.max_total_tokens, "scopes": []}
    wrapped = ToolProbeProvider(delegate, ledger, [])
    db = MemoryDB(output / "memory.sqlite") if group == "B" else None
    rt = None
    if db:
        project = db.register(output / "workspace")
        extraction = BudgetedProvider(extraction_delegate, ledger, [], capture_request_content=False)
        # 固定公开对照只使用人工批准的候选，保持 prepare/review/resume 口径。
        rt = ProjectRuntime(
            db, project, wrapped, ProviderExtractor(extraction, max_tokens=extraction_max_tokens,
                                                     reasoning_effort=extraction_reasoning_effort),
            model=config["model"], context_window_tokens=context_window_tokens, publish_reports=False,
        )
        bot, loop = rt.bot, rt.loop
    else:
        loop = AgentLoop(bus=MessageBus(), provider=wrapped, workspace=output / "workspace", model=config["model"],
                         context_window_tokens=context_window_tokens, max_iterations=4, restrict_to_workspace=True,
                         session_manager=SessionManager(output / "workspace", sessions_root=output / "sessions"))
        bot = Nanobot(loop)
    loop.set_runtime_max_iterations(4)
    tool_case = case["condition"] in {"schema", "multi-step", "bfcl"}
    tool_state = {"directories": ["document"], "files": {"document/final_report.pdf": "report"}}
    row = {"case": case["id"], "group": group, "run_id": state["run_id"], "mode": config["mode"],
           "answer": None, "stop_reason": None, "error": None, "failure_stage": "unknown", "conditions": config}
    scope = {}
    try:
        with evaluation_scope(langfuse_client, {"run_id": state["run_id"], "case": case["id"], "group": group, "phase": phase},
                              langfuse_configuration) as scope:
            if tool_case:
                for name in list(loop.tools.tool_names):
                    loop.tools.unregister(name)
                if case["condition"] == "bfcl":
                    from learning.public_compare import schema_for_transport, SimulatedTool
                    for f in case["functions"]:
                        loop.tools.register(SimulatedTool(f["name"].replace(".", "_"), f["description"], schema_for_transport(f["parameters"]), tool_state))
                elif case["condition"] == "schema":
                    f = deepcopy(case["function"])
                    f["parameters"]["type"] = "object"
                    loop.tools.register(LocalTool(f["name"], f["description"], f["parameters"], tool_state, output / "workspace"))
                else:
                    for name, keys in [("mkdir", ["path"]), ("mv", ["source", "destination"])]:
                        loop.tools.register(LocalTool(name, "Virtual workspace paths (relative or absolute within workspace). mkdir creates a directory; mv destination MUST be an existing directory. " + name,
                            {"type": "object", "properties": {k: {"type": "string"} for k in keys}, "required": keys}, tool_state, output / "workspace"))
                wrapped.expected_schema = deepcopy(loop.tools.get_definitions())
            if not saved:
                for source in case.get("sessions", []):
                    key = source["id"]
                    if rt:
                        db.bind(key, project)
                        await rt.prepare_session(key)
                    snapshot = await bot.sessions.ingest(key, source["messages"], source=key)
                    if rt:
                        db.enqueue(key)
                        with ledger.stage("extraction"):
                            synced = (await rt.sync()).get(key)
                        ledger.raise_if_stopped()
                        if synced is None or not synced.covers(snapshot):
                            # 只检查刚导入的同代范围，其他待办不影响本题。
                            if synced and synced.error:
                                row["failure_stage"] = synced.category or "extraction_unknown"
                                raise RuntimeError("memory extraction failed")
                            row["failure_stage"] = "memory_sync"
                            raise RuntimeError("memory sync pending")
                    if case["condition"] != "same-session":
                        # 临时 Dream 不接受 M1 项目查询上下文，沿用既有调度边界。
                        if rt:
                            rt._remove_context()
                        try:
                            m = await consolidate(loop, bot, key, ledger=ledger, dream_max_iterations=4)
                            state["maintenance"].append({k: m[k] for k in ("dream_completed", "dream_stop_reason", "dream_incompletion_reason")})
                        finally:
                            if rt:
                                rt._remove_context = bot.runtime.add_context_provider(rt.context)
            if phase == "prepare":
                if tool_case:
                    raise ValueError("tool baseline uses run, not review preparation")
                state["phase"] = "awaiting_review"
                row["stop_reason"] = "awaiting_review"
            else:
                key = case["sessions"][-1]["id"] if case["condition"] in {"same-session", "compacted"} else "query"
                query = case["question"]
                date = case.get("question_date")
                question = f"Question date: {date}\n{query}" if date else query
                at = None
                if rt:
                    if isinstance(date, str):
                        try:
                            at = _oracle_timestamp(date)
                        except ValueError:
                            # 自定义题可使用不明日期提示，此时沿用 Runtime 的默认查询时点。
                            pass
                    db.bind(key, project)
                    row["retrieved_sources"] = [r["source"] for r in db.retrieve(key, query, at=at, budget=3500)]
                # 标记回答开始：中断后不可自动重跑有副作用的工具回合。
                state["phase"] = "answering"
                write_json(state_path, state)
                with ledger.stage("answer"):
                    if rt:
                        # 从保存的题本派生，恢复时无需重写运行配置或已审核资料。
                        result = await rt.run(key, question, at=at, retrieval_query=query)
                    else:
                        result = await bot.run(question, session_key=key)
                # 仅把实际正常模型正文作为答案；运行占位及错误诊断不进入 QA。
                valid_answer = (not result.error and result.stop_reason in {"completed", "max_iterations"}
                                and result.content and result.content.strip() in wrapped.answer_contents)
                row.update(answer=result.content if valid_answer else None,
                           stop_reason=result.stop_reason, error=result.error,
                           diagnostic_content=result.content if not valid_answer else None)
                state["phase"] = "completed" if result.stop_reason == "completed" and not result.error else "stopped"
                if tool_case:
                    if case["condition"] == "bfcl":
                        row["tool_calls"] = [o["output"] for o in wrapped.tool_observations if "output" in o]
                        row["tool_score"] = {"failure_stage": None, "execution": None, "final_state": None}
                    else:
                        row["tool_score"] = score_tools(case, tool_state, wrapped.tool_observations, loop.tools.get_definitions())
                    row["failure_stage"] = row["tool_score"]["failure_stage"]
    except Exception as exc:
        state["phase"] = "stopped"
        row.update(stop_reason="budget_stopped" if ledger.stop_reason else "error", error=type(exc).__name__)
    finally:
        # 批次共享预算，但逐题仅加本段和此前该题的调用，避免把 A 用量算进 B。
        phase_calls = ledger.calls[call_start:]
        state["calls"].extend(phase_calls)
        if readback := scope.get("readback"):
            # flush 只提交导出，平台索引可能稍后补齐；收件不代表请求数量已对齐。
            generations = sum(str(item["type"]).lower() == "generation" for item in readback["observations"])
            readback.update(ledger_calls=len(phase_calls), generation_observations=generations,
                            generation_count_matches=generations == len(phase_calls))
        state["scopes"].append(scope)
        row["responses"] = wrapped.responses
        row["completed"] = state["phase"] == "completed"
        row["answered"] = bool(row["answer"] and row["answer"].strip())
        if case["condition"] == "bfcl":
            row["tool_calls"] = [c for r in wrapped.responses for c in (r["tool_calls"] or [])]
            row["response_diagnostics"] = {"responses": len(wrapped.responses),
                "later_tool_calls": sum(len(r["tool_calls"] or []) for r in wrapped.responses[1:])}
        row.update(usage=ledger.summary(calls=state["calls"]), review_count=len(state["reviews"]),
                   injected_memory_context=wrapped.injected_memories,
                   tool_state=tool_state if tool_case else None,
                   reviews=state["reviews"], maintenance=state["maintenance"], langfuse=state["scopes"],
                   trace_id=scope.get("trace_id"), observation_id=scope.get("observation_id"))
        write_json(state_path, state)
        write_json(output / "result.json", row)
        await rt.close() if rt else await bot.aclose()
        if db:
            db.close()
    return row


def answer_available(row: dict) -> bool:
    """兼容已有正常答案；错误终态和空白不能进入答案分母。"""
    return (row.get("answered", True) and not row.get("error")
            and row.get("stop_reason", "completed") in {"completed", "max_iterations"}
            and isinstance(row.get("answer"), str) and bool(row["answer"].strip()))


def score_answers(rows: list[dict], annotations: list[dict]) -> dict:
    """外部语义标注绑定完整答案与组别，未标注及脚本回答不进入 QA 分母。"""
    labels = {(a["case"], a["group"]): a for a in annotations}
    pairs, scores = {}, {}
    for row in rows:
        label = labels.get((row["case"], row["group"]))
        if not label or row["mode"] != "model" or not answer_available(row):
            continue
        if (label["answer"] != row["answer"] or not label.get("basis")
                or ("run_id" in row and label.get("run_id") != row["run_id"])
                or type(label.get("correct")) is not bool):
            raise ValueError("annotation must bind answer and provide boolean verdict and basis")
        pairs.setdefault(row["case"], {})[row["group"]] = label["correct"]
        scores.setdefault(row["group"], []).append(label["correct"])
    paired = [p for p in pairs.values() if "A" in p and "B" in p]
    return {"groups": {g: {"correct": sum(v), "denominator": len(v), "rate": sum(v)/len(v)} for g,v in scores.items()},
            "paired_denominator": len(paired), "improved": sum(not p["A"] and p["B"] for p in paired),
            "regressed": sum(p["A"] and not p["B"] for p in paired), "both_failed": sum(not p["A"] and not p["B"] for p in paired),
            "delta_percentage_points": 100*sum(int(p["B"])-int(p["A"]) for p in paired)/len(paired) if paired else None}


def prepare_data(directory: Path) -> None:
    """显式下载固定公开版本到仓库外；不读取用户配置或凭据。"""
    from urllib.request import urlopen
    directory.mkdir(parents=True, exist_ok=True)
    urls = {
        "oracle.json": f"https://huggingface.co/datasets/xiaowu0162/longmemeval-cleaned/resolve/{LME_REV}/longmemeval_oracle.json",
        "LME-license.md": f"https://huggingface.co/datasets/xiaowu0162/longmemeval-cleaned/raw/{LME_REV}/README.md",
        "BFCL-license.txt": f"https://raw.githubusercontent.com/ShishirPatil/gorilla/{BFCL_REV}/LICENSE",
    }
    for name in ("BFCL_v4_simple_python.json", "BFCL_v4_multi_turn_base.json"):
        urls[name] = f"https://raw.githubusercontent.com/ShishirPatil/gorilla/{BFCL_REV}/berkeley-function-call-leaderboard/bfcl_eval/data/{name}"
    for name, url in urls.items():
        with urlopen(url, timeout=60) as response:
            (directory / name).write_bytes(response.read())


def read_langfuse(client, trace_id: str, *, from_start_time: datetime | None = None) -> dict:
    """完整读取 observations 游标页；历史读回可指定起始时间，仅请求验收字段。"""
    now = datetime.now(timezone.utc)
    cursor = None
    observations = []
    while True:
        page = client.api.observations.get_many(trace_id=trace_id, fields="core,basic,model,usage",
            limit=100, from_start_time=from_start_time or now - timedelta(days=1),
            to_start_time=now + timedelta(minutes=5), **({"cursor": cursor} if cursor else {}))
        observations.extend({"id": o.id, "type": o.type, "level": o.level,
            **{key: getattr(o, key) for key in ("parent_observation_id", "model", "usage_details")
               if getattr(o, key, None) is not None}} for o in page.data if o.trace_id == trace_id)
        cursor = page.meta.cursor
        if not cursor:
            break
    return {"trace_id": trace_id, "observations": observations,
            "platform_received": bool(observations), "read_api": "observations_v2",
            "has_more": False}


def configured_langfuse(enabled: bool) -> tuple[object | None, dict]:
    """显式地址与凭据初始化 SDK 共享资源；状态仅含固定原因和缺失字段名。"""
    if not enabled:
        return None, {"status": "disabled"}
    import os
    fields = ("LANGFUSE_BASE_URL", "LANGFUSE_PUBLIC_KEY", "LANGFUSE_SECRET_KEY")
    missing = [key for key in fields if not os.environ.get(key)]
    if missing:
        return None, {"status": "missing_config", "missing_fields": missing}
    # 本地观测出口直连；仅添加 loopback，不改变远程 Provider 的代理选择。
    from urllib.parse import urlparse
    hostname = urlparse(os.environ["LANGFUSE_BASE_URL"]).hostname
    if hostname in {"127.0.0.1", "localhost", "::1"}:
        os.environ["NO_PROXY"] = ",".join(filter(None, [os.environ.get("NO_PROXY", ""), hostname]))
    try:
        from langfuse import Langfuse
    except ImportError:
        return None, {"status": "sdk_unavailable"}
    except Exception:
        return None, {"status": "init_error"}
    try:
        # SDK 4.7+ 构造器按 public key 共享资源，Provider get_client 复用同一目标。
        client = Langfuse(base_url=os.environ["LANGFUSE_BASE_URL"],
                          public_key=os.environ["LANGFUSE_PUBLIC_KEY"], secret_key=os.environ["LANGFUSE_SECRET_KEY"])
        if hostname in {"127.0.0.1", "localhost", "::1"}:
            # task observation 在导入时已建共享资源，重传构造参数不会替换旧 HTTP 客户端。
            # 用 SDK 公开 api setter 固定同目标的直连查询；不改 Provider 或导出器。
            import httpx
            from langfuse.api import LangfuseAPI
            client.api = LangfuseAPI(base_url=os.environ["LANGFUSE_BASE_URL"],
                username=os.environ["LANGFUSE_PUBLIC_KEY"], password=os.environ["LANGFUSE_SECRET_KEY"],
                httpx_client=httpx.Client(trust_env=False, timeout=5))
        return client, {"status": "ready"}
    except Exception:
        return None, {"status": "init_error"}


async def main(argv=None):
    """执行、审核、续行、评分各自有命令边界；评分分支不加载配置或初始化 Agent。"""
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    for command in ("run", "prepare", "resume"):
        command_parser = sub.add_parser(command)
        command_parser.add_argument("--output", type=Path, required=True)
        command_parser.add_argument("--cases", nargs="+", required=command != "resume")
        command_parser.add_argument("--groups", nargs="+", choices=("A", "B"), default=None)
        command_parser.add_argument("--provider-config", type=Path)
        command_parser.add_argument("--preset")
        command_parser.add_argument("--total-token-budget", type=int)
        command_parser.add_argument("--langfuse", action="store_true")
        command_parser.add_argument("--extraction-max-tokens", type=int, default=1500)
        command_parser.add_argument("--extraction-reasoning-effort", default="none")
        if command != "resume":
            command_parser.add_argument("--data", type=Path, required=True)
            command_parser.add_argument("--prepare", action="store_true")
    candidate_parser = sub.add_parser("candidates")
    candidate_parser.add_argument("--run", type=Path, required=True)
    candidate_parser.add_argument("--output", type=Path, required=True)
    review_parser = sub.add_parser("review")
    review_parser.add_argument("--run", type=Path, required=True)
    review_parser.add_argument("--decisions", type=Path, required=True)
    scoring = sub.add_parser("score")
    scoring.add_argument("--results", type=Path, required=True)
    scoring.add_argument("--annotations", type=Path, required=True)
    scoring.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    if args.command == "score":
        rows = json.loads(args.results.read_text(encoding="utf-8"))
        annotations = json.loads(args.annotations.read_text(encoding="utf-8"))
        write_json(args.output, score_answers(rows, annotations))
        return
    if args.command == "candidates":
        write_json(args.output, export_review(args.run))
        return
    if args.command == "review":
        apply_review(args.run, json.loads(args.decisions.read_text(encoding="utf-8")))
        return
    if args.extraction_max_tokens <= 0:
        parser.error("extraction max tokens must be positive")
    if args.total_token_budget is not None and args.total_token_budget <= 0:
        parser.error("token budget must be positive")
    if args.provider_config and (not args.preset or args.total_token_budget is None):
        parser.error("real mode requires explicit preset and token budget on every invocation")
    if args.command == "resume":
        batch = json.loads((args.output / "batch.json").read_text(encoding="utf-8"))
        if args.total_token_budget is not None and args.total_token_budget != batch["budget"]:
            parser.error("resume must retain this batch token budget")
    else:
        if args.prepare:
            prepare_data(args.data)
        cases, gold = load_cases(args.data)
        selected = [c for c in cases if c["id"] in args.cases]
        if {c["id"] for c in selected} != set(args.cases):
            parser.error("unknown case selection")
        groups = args.groups or ["A", "B"]
        entries = []
        for case in selected:
            for group in groups:
                if group == "B" and case["condition"] in {"schema", "multi-step"}:
                    continue
                entries.append({"case": case, "group": group, "directory": case["id"].replace(":", "_") + group})
        args.output.mkdir(parents=True, exist_ok=False)
        batch = {"budget": args.total_token_budget, "entries": entries}
        write_json(args.output / "batch.json", batch)
        # 评分参考仅在新批次根目录保存；A/B 共用，恢复与执行路径都不读取。
        selected_ids = {entry["case"]["id"] for entry in entries}
        grading = {item["id"]: item for item in gold if item["id"] in selected_ids}
        write_json(args.output / "grading-only.json", list(grading.values()))
    # 从各题持久调用段恢复批次账本，包含失败调用，不依赖进程内计数或 summary 反推。
    prior = []
    for entry in batch["entries"]:
        path = args.output / entry["directory"] / "run.json"
        if path.exists():
            prior.extend(json.loads(path.read_text(encoding="utf-8"))["calls"])
    shared_ledger = restore_ledger(prior, batch["budget"])
    options = {"extraction_max_tokens": args.extraction_max_tokens,
               "extraction_reasoning_effort": args.extraction_reasoning_effort}
    snapshot = None
    if args.provider_config:
        from nanobot.providers.factory import load_provider_snapshot
        snapshot = load_provider_snapshot(args.provider_config, preset_name=args.preset)
        options.update(provider=snapshot.provider, extractor=snapshot.provider, model=snapshot.model,
                       context_window_tokens=snapshot.context_window_tokens)
    client, langfuse_configuration = configured_langfuse(args.langfuse)
    try:
        for entry in batch["entries"]:
            if args.cases and entry["case"]["id"] not in args.cases:
                continue
            if args.groups and entry["group"] not in args.groups:
                continue
            directory = args.output / entry["directory"]
            if args.command == "resume":
                saved = json.loads((directory / "run.json").read_text(encoding="utf-8"))
                if saved["phase"] == "completed":
                    continue
            row = await run_case(entry["case"], entry["group"], directory, ledger=shared_ledger,
                                 phase=args.command, langfuse_client=client,
                                 langfuse_configuration=langfuse_configuration, **options)
            if row["stop_reason"] in {"budget_stopped", "error"}:
                break
    finally:
        rows = []
        for entry in batch["entries"]:
            path = args.output / entry["directory"] / "result.json"
            if path.exists():
                rows.append(json.loads(path.read_text(encoding="utf-8")))
        write_json(args.output / "results.json", rows)
        write_json(args.output / "summary.json", {"usage": shared_ledger.summary(), "qa": score_answers(rows, [])})
        if snapshot:
            await snapshot.provider.aclose()


if __name__ == "__main__":
    asyncio.run(main())
