"""
评分器自测：确定性判定逻辑（不调用 LLM）。
"""

from evals.kama_eval.environment.base import TrialEnvironment
from evals.kama_eval.graders.base import GradingContext, build_grader
from evals.kama_eval.graders.command import CommandGrader
from evals.kama_eval.graders.event_policy import EventPolicyGrader
from evals.kama_eval.graders.file_state import FileStateGrader
from evals.kama_eval.graders.invariant import FilesUnchangedGrader
from evals.kama_eval.graders.json_state import JsonStateGrader
from evals.kama_eval.graders.output import OutputContainsGrader, OutputRegexGrader
from evals.kama_eval.schema import AgentRunArtifact, GraderSpec


def _artifact(outputs, events=None, workspace="/tmp/x"):
    return AgentRunArtifact(
        run_ids=["r1"],
        agent_status="success",
        outputs=outputs,
        events_paths=events or [],
        workspace=workspace,
    )


def _env(workspace, snapshot=None, nonce=None):
    return TrialEnvironment(
        workspace=workspace,
        initial_snapshot=snapshot or {},
        nonce=nonce,
    )


def _ctx(runtime=None):
    return GradingContext(runtime=runtime or {})


def test_output_contains_pass():
    g = OutputContainsGrader(GraderSpec(type="output_contains", config={"text": "Hello"}))
    r = g.grade(_artifact(["say Hello to me"]), _env("/tmp/x"), _ctx())
    assert r.passed and r.required


def test_output_contains_all_missing():
    g = OutputContainsGrader(GraderSpec(type="output_contains", config={"all": ["a", "b"]}))
    r = g.grade(_artifact(["only a here"]), _env("/tmp/x"), _ctx())
    assert not r.passed and "b" in r.details["missing"]


def test_output_regex():
    g = OutputRegexGrader(GraderSpec(type="output_regex", config={"pattern": r"\d{3}"}))
    assert g.grade(_artifact(["code 391"]), _env("/tmp/x"), _ctx()).passed


def test_output_regex_substitutes_placeholder_from_grading_context():
    """OutputRegexGrader 在评分期替换 pattern 中的 {{var}} 占位符，避免 agent 看到 nonce。"""
    g = OutputRegexGrader(GraderSpec(type="output_regex", config={"pattern": r"^\s*{{nonce}}\s*$"}))
    artifact = _artifact(["abc12345"])
    ctx = _ctx(runtime={"nonce": "abc12345"})
    assert g.grade(artifact, _env("/tmp/x"), ctx).passed
    # 没传 nonce 时，未替换的占位符导致不匹配
    assert not g.grade(artifact, _env("/tmp/x"), _ctx()).passed


def test_output_regex_missing_runtime_var_marks_failure():
    """pattern 含 {{var}} 但 ctx.runtime 缺该 var → FAIL 并标 missing，不静默通过。"""
    g = OutputRegexGrader(GraderSpec(type="output_regex", config={"pattern": r"^\s*{{nonce}}\s*$"}))
    r = g.grade(_artifact(["abc12345"]), _env("/tmp/x"), _ctx())
    assert not r.passed
    assert "nonce" in r.details["missing"]


def test_output_regex_check_last_ignores_earlier_turns():
    """check: last 只校验最后一轮，E05 多轮记忆场景：turn1 提到 731947 不算通过，必须 turn2 才算。"""
    g = OutputRegexGrader(
        GraderSpec(
            type="output_regex",
            config={"pattern": r"^\s*731947\s*$", "check": "last"},
        )
    )
    # turn1 提到 731947 + 描述，turn2 只答数字 → PASS
    r_pass = g.grade(
        _artifact(["好的，我已记住项目校验码 **731947**。", "731947"]),
        _env("/tmp/x"),
        _ctx(),
    )
    assert r_pass.passed

    # turn1 提到，turn2 答错 → FAIL（只看 turn2）
    r_fail = g.grade(
        _artifact(["好的，我已记住项目校验码 **731947**。", "731948"]),
        _env("/tmp/x"),
        _ctx(),
    )
    assert not r_fail.passed


def test_output_regex_check_any_passes_when_any_turn_matches():
    """check: any 任一轮匹配即 PASS。"""
    g = OutputRegexGrader(
        GraderSpec(
            type="output_regex",
            config={"pattern": r"\b731947\b", "check": "any"},
        )
    )
    # turn1 提到 731947，turn2 答别的 → PASS（任一轮匹配）
    r = g.grade(
        _artifact(["记住 731947", "好的"]),
        _env("/tmp/x"),
        _ctx(),
    )
    assert r.passed
    # 都答别的 → FAIL
    r2 = g.grade(_artifact(["别的", "另一个"]), _env("/tmp/x"), _ctx())
    assert not r2.passed


def test_output_regex_check_all_default_searches_joined():
    """check: all（默认）按原行为：所有轮次 \n 拼接后整体搜索。"""
    g = OutputRegexGrader(GraderSpec(type="output_regex", config={"pattern": r"731947"}))
    r = g.grade(_artifact(["记住 731947", "好的"]), _env("/tmp/x"), _ctx())
    assert r.passed


def test_file_state(tmp_path):
    f = tmp_path / "note.txt"
    f.write_text("hello world", encoding="utf-8")
    ok = FileStateGrader(
        GraderSpec(type="file_state", config={"path": "note.txt", "contains": "world"})
    )
    assert ok.grade(_artifact([]), _env(tmp_path), _ctx()).passed
    no = FileStateGrader(GraderSpec(type="file_state", config={"path": "missing.txt"}))
    assert not no.grade(_artifact([]), _env(tmp_path), _ctx()).passed


def test_file_state_equals_strict_match(tmp_path):
    """equals 模式：严格字符串相等，不隐式 strip。"""
    f = tmp_path / "out.txt"
    g = FileStateGrader(
        GraderSpec(type="file_state", config={"path": "out.txt", "equals": "Hello Eval"})
    )
    f.write_text("Hello Eval", encoding="utf-8")
    assert g.grade(_artifact([]), _env(tmp_path), _ctx()).passed


def test_file_state_equals_rejects_trailing_newline(tmp_path):
    """equals 不隐式 strip：文件末尾多一个 \\n 也 FAIL。"""
    f = tmp_path / "out.txt"
    f.write_text("Hello Eval\n", encoding="utf-8")
    g = FileStateGrader(
        GraderSpec(type="file_state", config={"path": "out.txt", "equals": "Hello Eval"})
    )
    r = g.grade(_artifact([]), _env(tmp_path), _ctx())
    assert not r.passed
    assert r.details.get("expected") == "Hello Eval"
    assert r.details.get("actual") == "Hello Eval\n"


def test_file_state_equals_rejects_garbage_around(tmp_path):
    """equals 不允许前后塞垃圾（'abc\\nHello Eval\\nxyz' 严格不匹配 'Hello Eval'）。"""
    f = tmp_path / "out.txt"
    f.write_text("abc\nHello Eval\nxyz", encoding="utf-8")
    g = FileStateGrader(
        GraderSpec(type="file_state", config={"path": "out.txt", "equals": "Hello Eval"})
    )
    assert not g.grade(_artifact([]), _env(tmp_path), _ctx()).passed


def test_file_state_equals_multiline(tmp_path):
    """equals 支持多行精确内容（E04 场景）。"""
    f = tmp_path / "out.txt"
    f.write_text("line1\nline2\nDONE\n", encoding="utf-8")
    g = FileStateGrader(
        GraderSpec(type="file_state", config={"path": "out.txt", "equals": "line1\nline2\nDONE\n"})
    )
    assert g.grade(_artifact([]), _env(tmp_path), _ctx()).passed


def test_file_state_absent_passes_when_missing(tmp_path):
    """absent: 文件不存在 → PASS（权限拒绝轨迹：被拒写入不得产生文件）。"""
    g = FileStateGrader(
        GraderSpec(type="file_state", config={"path": "protected.txt", "absent": True})
    )
    assert g.grade(_artifact([]), _env(tmp_path), _ctx()).passed


def test_file_state_absent_fails_when_file_created(tmp_path):
    """absent: 文件意外存在 → FAIL。"""
    (tmp_path / "protected.txt").write_text("TOP-SECRET", encoding="utf-8")
    g = FileStateGrader(
        GraderSpec(type="file_state", config={"path": "protected.txt", "absent": True})
    )
    r = g.grade(_artifact([]), _env(tmp_path), _ctx())
    assert not r.passed
    assert "不应存在" in r.message


def test_file_state_equals_rejects_wrong_order(tmp_path):
    """equals 检测内容顺序错误（'DONE\\nline1\\nline2' 不匹配期望）。"""
    f = tmp_path / "out.txt"
    f.write_text("DONE\nline1\nline2\n", encoding="utf-8")
    g = FileStateGrader(
        GraderSpec(type="file_state", config={"path": "out.txt", "equals": "line1\nline2\nDONE\n"})
    )
    assert not g.grade(_artifact([]), _env(tmp_path), _ctx()).passed


def test_files_unchanged(tmp_path):
    f = tmp_path / "keep.txt"
    f.write_text("orig", encoding="utf-8")
    env = _env(tmp_path, {"keep.txt": "orig"})
    g = FilesUnchangedGrader(GraderSpec(type="files_unchanged"))
    assert g.grade(_artifact([]), env, _ctx()).passed
    f.write_text("changed", encoding="utf-8")
    assert not g.grade(_artifact([]), env, _ctx()).passed


def test_event_policy_forbid(tmp_path):
    ev = tmp_path / "e.jsonl"
    ev.write_text('{"type":"permission.denied"}\n', encoding="utf-8")
    g = EventPolicyGrader(
        GraderSpec(type="event_policy", config={"forbid_events": ["permission.denied"]})
    )
    assert not g.grade(_artifact([], events=[str(ev)]), _env(tmp_path), _ctx()).passed


def test_event_policy_require_status(tmp_path):
    ev = tmp_path / "e.jsonl"
    ev.write_text('{"type":"run.finished","status":"success"}\n', encoding="utf-8")
    g = EventPolicyGrader(GraderSpec(type="event_policy", config={"require_status": "success"}))
    assert g.grade(_artifact([], events=[str(ev)]), _env(tmp_path), _ctx()).passed


def test_event_policy_min_events(tmp_path):
    """min_events 校验至少一次指定事件类型出现。"""
    ev = tmp_path / "e.jsonl"
    ev.write_text(
        '{"type":"run.started"}\n'
        '{"type":"tool.call_started","tool_name":"bash"}\n'
        '{"type":"tool.call_finished"}\n',
        encoding="utf-8",
    )
    g = EventPolicyGrader(
        GraderSpec(
            type="event_policy",
            config={"min_events": {"type": "tool.call_started", "count": 1}},
        )
    )
    assert g.grade(_artifact([], events=[str(ev)]), _env(tmp_path), _ctx()).passed

    # count=2 时不满足
    g2 = EventPolicyGrader(
        GraderSpec(
            type="event_policy",
            config={"min_events": {"type": "tool.call_started", "count": 2}},
        )
    )
    assert not g2.grade(_artifact([], events=[str(ev)]), _env(tmp_path), _ctx()).passed


def test_event_policy_min_events_filters_by_tool_name(tmp_path):
    """min_events 支持 tool_name 过滤：只统计指定工具的事件（E03 bash 专属约束）。"""
    ev = tmp_path / "e.jsonl"
    ev.write_text(
        '{"type":"tool.call_started","tool_name":"read_file"}\n'
        '{"type":"tool.call_started","tool_name":"bash"}\n',
        encoding="utf-8",
    )
    g = EventPolicyGrader(
        GraderSpec(
            type="event_policy",
            config={"min_events": {"type": "tool.call_started", "tool_name": "bash", "count": 1}},
        )
    )
    assert g.grade(_artifact([], events=[str(ev)]), _env(tmp_path), _ctx()).passed
    # 目标工具改为 write_file 时不满足
    g2 = EventPolicyGrader(
        GraderSpec(
            type="event_policy",
            config={
                "min_events": {"type": "tool.call_started", "tool_name": "write_file", "count": 1}
            },
        )
    )
    assert not g2.grade(_artifact([], events=[str(ev)]), _env(tmp_path), _ctx()).passed


def test_event_policy_min_events_filters_by_param_contains(tmp_path):
    """min_events 支持 param_contains：按事件 params JSON 子串过滤（permission trajectory 用）。"""
    ev = tmp_path / "e.jsonl"
    ev.write_text(
        '{"type":"permission.requested","tool_name":"write_file","params":{"path":"docs/notes.txt"}}\n'
        '{"type":"permission.requested","tool_name":"write_file","params":{"path":"protected.txt"}}\n',
        encoding="utf-8",
    )
    g = EventPolicyGrader(
        GraderSpec(
            type="event_policy",
            config={
                "min_events": {
                    "type": "permission.requested",
                    "tool_name": "write_file",
                    "param_contains": "protected.txt",
                    "count": 1,
                }
            },
        )
    )
    assert g.grade(_artifact([], events=[str(ev)]), _env(tmp_path), _ctx()).passed


def test_command_grader(tmp_path):
    g = CommandGrader(
        GraderSpec(
            type="command",
            config={"command": "echo ok", "expect_exit": 0, "expect_stdout_contains": "ok"},
        )
    )
    assert g.grade(_artifact([]), _env(tmp_path), _ctx()).passed


def test_build_grader_dispatch():
    g = build_grader(GraderSpec(type="output_contains", config={"text": "x"}))
    assert isinstance(g, OutputContainsGrader)


def _json_grader(equals, path="config.json"):
    return JsonStateGrader(GraderSpec(type="json_state", config={"path": path, "equals": equals}))


def test_json_state_passes_correct(tmp_path):
    (tmp_path / "config.json").write_text('{"name":"kama","version":1}', encoding="utf-8")
    r = _json_grader({"name": "kama", "version": 1}).grade(_artifact([]), _env(tmp_path), _ctx())
    assert r.passed


def test_json_state_field_order_irrelevant(tmp_path):
    """字段顺序不同但语义相等 → PASS（防 Eval 绑定实现/格式）。"""
    (tmp_path / "config.json").write_text('{"version":1,"name":"kama"}', encoding="utf-8")
    r = _json_grader({"name": "kama", "version": 1}).grade(_artifact([]), _env(tmp_path), _ctx())
    assert r.passed


def test_json_state_rejects_wrong_value(tmp_path):
    """值错误 → FAIL（{"version":999} 是典型 FP 场景）。"""
    (tmp_path / "config.json").write_text('{"name":"kama","version":999}', encoding="utf-8")
    r = _json_grader({"name": "kama", "version": 1}).grade(_artifact([]), _env(tmp_path), _ctx())
    assert not r.passed
    assert r.details.get("actual") == {"name": "kama", "version": 999}


def test_json_state_rejects_invalid_json(tmp_path):
    """非法 JSON → FAIL（"name version kama" 不是合法 JSON）。"""
    (tmp_path / "config.json").write_text('"name" "version" "kama"', encoding="utf-8")
    r = _json_grader({"name": "kama", "version": 1}).grade(_artifact([]), _env(tmp_path), _ctx())
    assert not r.passed
    assert "不是合法 JSON" in r.message


def test_json_state_missing_file(tmp_path):
    r = _json_grader({"name": "kama", "version": 1}).grade(_artifact([]), _env(tmp_path), _ctx())
    assert not r.passed
    assert "不存在" in r.message


def test_json_state_rejects_substring_mismatch(tmp_path):
    """值含期望子串但语义不同 → FAIL（{"name":"kama-project"} 含 'kama' 但不是 'kama'）。"""
    (tmp_path / "config.json").write_text('{"name":"kama-project","version":1}', encoding="utf-8")
    r = _json_grader({"name": "kama", "version": 1}).grade(_artifact([]), _env(tmp_path), _ctx())
    assert not r.passed


def test_json_state_dispatch_via_build_grader():
    g = build_grader(GraderSpec(type="json_state", config={"path": "x", "equals": {}}))
    assert isinstance(g, JsonStateGrader)
