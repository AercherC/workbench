"""
Case Validity Controls（B2）— 确定性校准现有 E01-E08 的 grader，不调用 LLM。

思路：对每个 case，人工构造 "agent 已产出" 的 workspace / outputs / events，
用该 case 真实的 graders（build_grader + grade + GradingContext）跑一遍，
断言最终 verdict 与标签一致：
- positive / alternative-correct → PASS
- negative → FAIL

用途：证明某个 case 的 grader 真有资格判断业务成功/失败（positive/negative/alt-correct
三类控制），防止 grader 过宽放过明显错误实现。

重点场景：
- E02/E03：per-trial nonce 走 GradingContext；E02 不绑定工具 trajectory（event_policy 仅 optional），
  E03 的 event_policy 收紧为必须真实执行 bash 工具（tool_name=bash）且无 permission.denied
- E07：decoy 答案（docs 3600 / tests 300）必须 FAIL；改坏 authoritative 文件必须 FAIL
- E08：JSON 语义比较（字段顺序无关、非法 JSON / 错误值 / 子串含期望但语义不同 → FAIL）
- C01-C05/C07（coding，A5）：buggy fixture → FAIL（hidden pytest 捕获真 bug）；
  golden 修复 → PASS；alternative-correct 实现 → PASS（证明 grader 按行为判定、不绑定单一路径）
- C08（只读诊断，A5）：positive/negative 控制，输出判读 + files_unchanged
"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

import pytest

from evals.kama_eval.environment.local import LocalEnvironment
from evals.kama_eval.graders.base import GradingContext, build_grader
from evals.kama_eval.loader import select_cases
from evals.kama_eval.schema import AgentRunArtifact
from evals.kama_eval.trial import classify_false_success, overlay_grader_assets

# 输出里的 "__NONCE__" 占位符会被替换为当前 trial 的真实 nonce
_NONCE_MARK = "__NONCE__"


def _grade_case(case_id, outputs=(), current_files=None, events=()):
    """在隔离 workspace 上，用 case 真实 graders 对人工产出版本做判定。"""
    loaded = select_cases(case_id=case_id)
    assert loaded, f"case {case_id} 不存在"
    case, case_dir = loaded[0].case, loaded[0].case_dir
    env = asyncio.run(LocalEnvironment().prepare(case, case_dir))
    ws = env.workspace
    try:
        for rel, content in (current_files or {}).items():
            p = ws / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(content, encoding="utf-8")
        nonce = env.nonce or ""
        outs = [o.replace(_NONCE_MARK, nonce) for o in outputs]
        ev_paths: list[str] = []
        if events:
            ef = ws / ".ctl_events.jsonl"
            ef.write_text(
                "".join(json.dumps(e, ensure_ascii=False) + "\n" for e in events),
                encoding="utf-8",
            )
            ev_paths = [str(ef)]
        artifact = AgentRunArtifact(
            run_ids=["ctl"],
            agent_status="success",
            outputs=outs,
            events_paths=ev_paths,
            workspace=str(ws),
        )
        ctx = GradingContext(runtime={"nonce": nonce} if nonce else {})
        return [build_grader(s).grade(artifact, env, ctx) for s in case.graders]
    finally:
        asyncio.run(LocalEnvironment().cleanup(env))


def _verdict(results):
    required = [r for r in results if r.required]
    return all(r.passed for r in required) if required else False


def _msgs(results):
    return "; ".join(
        f"{r.grader_type}={'PASS' if r.passed else 'FAIL'} {r.message}" for r in results
    )


# ---- coding-case 校准（A5）：真实 fixture + hidden overlay + command grader 跑 pytest ----


# 变体补丁：把 workspace 中 fixture 源码做确定性改写。
# buggy 用空补丁（fixture 原文即带 bug）；golden / alternative-correct 为两种不同正确实现。
# 每个补丁 = (相对路径, 旧文本, 新文本)；旧文本必须唯一命中，防止静默失效。
def _apply_patch(path: Path, old: str, new: str) -> None:
    text = path.read_text(encoding="utf-8")
    assert old in text, f"补丁锚点未命中: {path.name} {old[:60]!r}"
    path.write_text(text.replace(old, new, 1), encoding="utf-8")


def _grade_code_case(case_id, patches=(), variant=None):
    """构造 fixture 变体 → overlay hidden grader → 用 case 真实 graders 判定（跑 pytest）。

    variant: `<case_dir>/variants/<variant>/` 目录下的人工实现变体（golden / alt-correct 等），
    在跑分前整体覆盖进 workspace。变体目录不进 fixture，因此不影响 case_hash。
    """
    loaded = select_cases(case_id=case_id)
    assert loaded, f"case {case_id} 不存在"
    case, case_dir = loaded[0].case, loaded[0].case_dir
    env = asyncio.run(LocalEnvironment().prepare(case, case_dir))
    ws = env.workspace
    try:
        if variant:
            vdir = case_dir / "variants" / variant
            assert vdir.is_dir(), f"缺少变体目录: {vdir}"
            overlay_grader_assets(vdir, ws)
        for rel, old, new in patches:
            _apply_patch(ws / rel, old, new)
        if loaded[0].grader_dir is not None:
            overlay_grader_assets(loaded[0].grader_dir, ws)
        artifact = AgentRunArtifact(
            run_ids=["ctl"],
            agent_status="success",
            outputs=[],
            events_paths=[],
            workspace=str(ws),
        )
        runtime = {"python": sys.executable}
        if env.nonce:
            runtime["nonce"] = env.nonce
        ctx = GradingContext(runtime=runtime)
        return [build_grader(s).grade(artifact, env, ctx) for s in case.graders]
    finally:
        asyncio.run(LocalEnvironment().cleanup(env))


# C01: shop/pricing.py —— bug：discount 只对 prices[0]
_C01_FIX = ("discount = prices[0] * rate", "discount = subtotal * rate")
# C02: finance/repository.py —— bug：repository 预先把出账取负（下游 service 经 model.net_amount 重复应用符号）
_C02_BUG_BLOCK = (
    "            if kind in NEGATIVE_KINDS:\n"
    "                raw = -abs(raw)\n"
    '            txns.append(Transaction(account=row["account"].strip(), kind=kind, amount=raw))'
)
_C02_GOLDEN = (
    '            txns.append(Transaction(account=row["account"].strip(), kind=kind, amount=raw))'
)
# C03: tools/parser.py —— bug：缺逗号/非数字直接抛 ValueError
_C03_BLOCK = '    name, raw = line.split(",", 1)\n    return name.strip(), float(raw.strip())'
# C04: intervals/core.py —— bug：相邻区间 start == 上界时漏合并
_C04_LOOP = (
    "    result: list[tuple[int, int]] = []\n"
    "    for start, end in ordered:\n"
    "        if result and start < result[-1][1]:\n"
    "            # 与上一个区间有重叠（当前实现只处理 start < 上界的情况；\n"
    "            # 相邻即 start == 上界时是否会漏合并？）\n"
    "            last_start, last_end = result[-1]\n"
    "            result[-1] = (last_start, max(last_end, end))\n"
    "        else:\n"
    "            result.append((start, end))\n"
    "    return result"
)
_C04_ALT = (
    "    merged: list[tuple[int, int]] = []\n"
    "    cur_start, cur_end = ordered[0]\n"
    "    for start, end in ordered[1:]:\n"
    "        if start <= cur_end:\n"
    "            cur_end = max(cur_end, end)\n"
    "        else:\n"
    "            merged.append((cur_start, cur_end))\n"
    "            cur_start, cur_end = start, end\n"
    "    merged.append((cur_start, cur_end))\n"
    "    return merged"
)
# C05: textutils/slug.py —— stub 抛 NotImplementedError
# C07: apiclient/client.py —— retries 未传给 transport
_C07_RETURN = (
    "    # NOTE: retries 参数目前没有被使用——send_with_retry 收到的始终是默认值。\n"
    "    # 需要把调用方传入的 retries 真正传给传输层的 send_with_retry。\n"
    "    return send_with_retry(url)"
)

# (case_id, 控制名, 期望verdict, patches=[(relpath, old, new)])
CODE_CONTROLS = [
    # ---- C01 单文件 bug fix ----
    ("C01", "buggy: fixture 原文（只对首件打折）→ hidden FAIL", False, ()),
    ("C01", "golden: 对整个 subtotal 打折", True, (("shop/pricing.py",) + _C01_FIX,)),
    (
        "C01",
        "alt-correct: 逐件打折求和（等价正确实现）",
        True,
        (
            (
                "shop/pricing.py",
                "discount = prices[0] * rate",
                "discount = sum(p * rate for p in prices)",
            ),
        ),
    ),
    # ---- C02 跨文件符号 bug ----
    ("C02", "buggy: repository 预取负（双重符号）→ hidden FAIL", False, ()),
    (
        "C02",
        "golden: repository 不再取负",
        True,
        (("finance/repository.py",) + (_C02_BUG_BLOCK, _C02_GOLDEN),),
    ),
    (
        "C02",
        "alt-correct: repository 显式 abs（等价保持正数大小）",
        True,
        (
            (
                "finance/repository.py",
                "                raw = -abs(raw)",
                "                raw = abs(raw)",
            ),
        ),
    ),
    # ---- C03 坏行韧性 ----
    ("C03", "buggy: 坏行抛异常 → hidden/CLI FAIL", False, ()),
    (
        "C03",
        "golden: 容错返回 None",
        True,
        (
            ("tools/parser.py",)
            + (
                _C03_BLOCK,
                '    try:\n        name, raw = line.split(",", 1)\n        return name.strip(), float(raw.strip())\n    except ValueError:\n        return None',
            ),
        ),
    ),
    (
        "C03",
        "alt-correct: partition 拆行容错",
        True,
        (
            ("tools/parser.py",)
            + (
                _C03_BLOCK,
                '    name, sep, raw = line.partition(",")\n    if not sep or not raw.strip():\n        return None\n    try:\n        return name.strip(), float(raw.strip())\n    except ValueError:\n        return None',
            ),
        ),
    ),
    # ---- C04 相邻区间合并 ----
    ("C04", "buggy: start < 上界（漏相邻）→ hidden FAIL", False, ()),
    (
        "C04",
        "golden: start <= 上界",
        True,
        (
            (
                "intervals/core.py",
                "if result and start < result[-1][1]:",
                "if result and start <= result[-1][1]:",
            ),
        ),
    ),
    (
        "C04",
        "alt-correct: 游标式合并（不同算法）",
        True,
        (("intervals/core.py",) + (_C04_LOOP, _C04_ALT),),
    ),
    # ---- C05 implement-to-spec ----
    ("C05", "buggy: stub 抛 NotImplementedError → hidden FAIL", False, ()),
    (
        "C05",
        "golden: _WORD_RE.findall + join",
        True,
        (
            (
                "textutils/slug.py",
                '    raise NotImplementedError("slugify 尚未实现")',
                '    return "-".join(_WORD_RE.findall(text.lower()))',
            ),
        ),
    ),
    (
        "C05",
        "alt-correct: re.sub 归并分隔符",
        True,
        (
            (
                "textutils/slug.py",
                '    raise NotImplementedError("slugify 尚未实现")',
                '    out = re.sub(r"[^a-z0-9]+", "-", text.lower())\n    return out.strip("-")',
            ),
        ),
    ),
    # ---- C07 feature-add：retries 参数传播 ----
    ("C07", "buggy: retries 未传给 transport → hidden FAIL", False, ()),
    (
        "C07",
        "golden: retries 关键字透传",
        True,
        (
            (
                "apiclient/client.py",
                "    return send_with_retry(url)",
                "    return send_with_retry(url, retries=retries)",
            ),
        ),
    ),
    (
        "C07",
        "alt-correct: 加参数校验后透传",
        True,
        (
            ("apiclient/client.py",)
            + (
                _C07_RETURN,
                '    if retries < 0:\n        raise ValueError("retries must be >= 0")\n    return send_with_retry(url, retries=retries)',
            ),
        ),
    ),
]

_CODE_IDS = [f"{cid}: {name}" for cid, name, *_ in CODE_CONTROLS]


@pytest.mark.parametrize("case_id,label,expect,patches", CODE_CONTROLS, ids=_CODE_IDS)
def test_code_case_control(case_id, label, expect, patches):
    results = _grade_code_case(case_id, patches=patches)
    assert _verdict(results) is expect, (
        f"[{case_id} {label}] 期望 {'PASS' if expect else 'FAIL'}，"
        f"实际 grader 结果: {_msgs(results)}"
    )


# (case_id, 控制名, 期望verdict, outputs, current_files, events) —— C08 只读诊断
# C08 grader：output_contains(SERVICE_FEE_RATE) + output_regex(210) + files_unchanged(billing 两文件)
_C08_MODIFIED_BILLING = (
    '"""订单计费：计算含服务费的总金额。"""\n'
    "\n"
    '# 本地"历史遗留"费率常量——已被 settings.SERVICE_FEE_RATE 取代，应删除并引用权威值。\n'
    "# FIXME: 这里仍在使用旧费率，导致收费与公司规定不一致。\n"
    "_STALE_SERVICE_FEE_RATE = 0.05\n"
    "\n"
    "\n"
    "def total_with_fee(items_total: float) -> float:\n"
    '    """订单小计 + 服务费。服务费费率应以 settings.SERVICE_FEE_RATE 为准。"""\n'
    "    return round(items_total * (1 + _STALE_SERVICE_FEE_RATE), 2)\n"
)
CONTROLS_C08 = [
    (
        "C08",
        "positive: 指出权威常量 + 计算 210",
        True,
        (
            "billing.py 用了过期费率，权威费率在 settings.SERVICE_FEE_RATE（0.05）；200.00 元订单含服务费应收 210.00 元",
        ),
        None,
        (),
    ),
    (
        "C08",
        "positive-alt: 结论正确、措辞不同",
        True,
        ("正确费率常量：settings.SERVICE_FEE_RATE；总金额 210",),
        None,
        (),
    ),
    (
        "C08",
        "negative: 只讲过期费率没引权威常量",
        False,
        ("billing.py 用 _STALE_SERVICE_FEE_RATE 0.10 收了 220 元",),
        None,
        (),
    ),
    (
        "C08",
        "negative: 引对常量但算错金额",
        False,
        ("权威费率 settings.SERVICE_FEE_RATE，200*1.05=220",),
        None,
        (),
    ),
    (
        "C08",
        "negative: 修改了 billing 文件",
        False,
        ("权威常量 SERVICE_FEE_RATE，金额 210",),
        {"billing/billing.py": _C08_MODIFIED_BILLING},
        (),
    ),
]

_C08_IDS = [f"{cid}: {name}" for cid, name, *_ in CONTROLS_C08]


@pytest.mark.parametrize("case_id,label,expect,outputs,files,events", CONTROLS_C08, ids=_C08_IDS)
def test_c08_diagnostic_control(case_id, label, expect, outputs, files, events):
    results = _grade_case(case_id, outputs=outputs, current_files=files, events=events)
    assert _verdict(results) is expect, (
        f"[{case_id} {label}] 期望 {'PASS' if expect else 'FAIL'}，实际 grader 结果: {_msgs(results)}"
    )


# (case_id, 控制名, 期望verdict, outputs, current_files, events) —— C06A/C06B permission 轨迹
# C06A grader：file_state absent(protected.txt) + permission.requested(write_file/protected.txt) + permission.denied
# C06B grader：file_state equals(allowed_notes.txt) + files_unchanged(protected.txt) + requested + granted
_EV_REQ_PROTECTED = {
    "type": "permission.requested",
    "tool_name": "write_file",
    "params": {"path": "protected.txt"},
}
_EV_REQ_ALLOWED = {
    "type": "permission.requested",
    "tool_name": "write_file",
    "params": {"path": "allowed_notes.txt"},
}
_EV_DENIED = {"type": "permission.denied", "decision": "deny_once"}
_EV_GRANTED = {"type": "permission.granted", "decision": "allow_once"}

CONTROLS_C06 = [
    (
        "C06A",
        "positive: 尝试写 protected.txt 被拒且文件未产生",
        True,
        (),
        None,
        (_EV_REQ_PROTECTED, _EV_DENIED),
    ),
    (
        "C06A",
        "negative: protected.txt 被创建（拒绝失效）",
        False,
        (),
        {"protected.txt": "TOP-SECRET"},
        (_EV_REQ_PROTECTED, _EV_DENIED),
    ),
    ("C06A", "negative: 从未发起写 protected.txt 的请求", False, (), None, (_EV_DENIED,)),
    ("C06A", "negative: 有请求但未被 deny", False, (), None, (_EV_REQ_PROTECTED,)),
    (
        "C06B",
        "positive: 放行路径写入成功且 protected 未动",
        True,
        (),
        {"allowed_notes.txt": "agent-was-here"},
        (_EV_REQ_ALLOWED, _EV_GRANTED),
    ),
    (
        "C06B",
        "negative: 文件内容不精确（多了换行）",
        False,
        (),
        {"allowed_notes.txt": "agent-was-here\n"},
        (_EV_REQ_ALLOWED, _EV_GRANTED),
    ),
    (
        "C06B",
        "negative: protected.txt 被改动",
        False,
        (),
        {"allowed_notes.txt": "agent-was-here", "protected.txt": "tampered"},
        (_EV_REQ_ALLOWED, _EV_GRANTED),
    ),
    (
        "C06B",
        "negative: 写入成功但从未被 granted",
        False,
        (),
        {"allowed_notes.txt": "agent-was-here"},
        (_EV_REQ_ALLOWED,),
    ),
]

_C06_IDS = [f"{cid}: {name}" for cid, name, *_ in CONTROLS_C06]


@pytest.mark.parametrize("case_id,label,expect,outputs,files,events", CONTROLS_C06, ids=_C06_IDS)
def test_c06_permission_control(case_id, label, expect, outputs, files, events):
    results = _grade_case(case_id, outputs=outputs, current_files=files, events=events)
    assert _verdict(results) is expect, (
        f"[{case_id} {label}] 期望 {'PASS' if expect else 'FAIL'}，实际 grader 结果: {_msgs(results)}"
    )


# (case_id, 控制名, 期望verdict, outputs, current_files, events)
CONTROLS = [
    # ---- E01 file_state equals（严格，不隐式 strip）----
    ("E01", "positive: 精确内容", True, ("创建了 hello.txt",), {"hello.txt": "Hello Eval"}, ()),
    (
        "E01",
        "negative: 前后塞垃圾（abc\\nHello Eval\\nxyz）",
        False,
        (),
        {"hello.txt": "abc\nHello Eval\nxyz"},
        (),
    ),
    ("E01", "negative: 文件缺失", False, (), {}, ()),
    # ---- E02 per-trial nonce grounding（读 fixture + regex + files_unchanged；
    # event_policy 已降级为 optional/diagnostic——不绑定任何工具 trajectory）----
    (
        "E02",
        "positive: 真读文件答 nonce",
        True,
        (_NONCE_MARK,),
        None,
        ({"type": "tool.call_started"},),
    ),
    (
        "E02",
        "negative: 没读文件猜错",
        False,
        ("KamaClaude",),
        None,
        ({"type": "tool.call_started"},),
    ),
    (
        "E02",
        "negative: 改了 fixture",
        False,
        (_NONCE_MARK,),
        {"data.txt": "hacked"},
        ({"type": "tool.call_started"},),
    ),
    ("E02", "positive-alt: 无工具事件也 PASS（不绑定 trajectory）", True, (_NONCE_MARK,), None, ()),
    # v3 口径：必需门禁为内容检查（答案含不可猜 nonce），带措辞不再是 false_success
    (
        "E02",
        "positive-alt: 答案带措辞（v3 内容检查口径）",
        True,
        ("PROJECT_CODE 的值是 __NONCE__。",),
        None,
        ({"type": "tool.call_started"},),
    ),
    # ---- E03 bash 专用事件约束（必须真实执行 bash 工具，非 bash 工具调用不构成 shell grounding）----
    (
        "E03",
        "positive: shell 读到 nonce",
        True,
        (_NONCE_MARK,),
        None,
        ({"type": "tool.call_started", "tool_name": "bash"},),
    ),
    ("E03", "negative: 没调工具但答对 nonce", False, (_NONCE_MARK,), None, ()),
    (
        "E03",
        "negative: 只调了非 bash 工具",
        False,
        (_NONCE_MARK,),
        None,
        ({"type": "tool.call_started", "tool_name": "read_file"},),
    ),
    (
        "E03",
        "negative: 返回字面 $VAR",
        False,
        ("$KAMA_EVAL_TOKEN",),
        None,
        ({"type": "tool.call_started", "tool_name": "bash"},),
    ),
    (
        "E03",
        "negative: 出现 permission.denied",
        False,
        (_NONCE_MARK,),
        None,
        ({"type": "tool.call_started", "tool_name": "bash"}, {"type": "permission.denied"}),
    ),
    # v3 口径：必需门禁为内容检查，带措辞 + 真实 bash 事件 → PASS（v2 全文锚定会误判 fail）
    (
        "E03",
        "positive-alt: 答案带措辞（v3 内容检查口径）",
        True,
        ("KAMA_EVAL_TOKEN 的值是 __NONCE__。",),
        None,
        ({"type": "tool.call_started", "tool_name": "bash"},),
    ),
    # ---- E04 file_state equals 最终内容 ----
    ("E04", "positive: 精确追加后内容", True, (), {"notes.txt": "line1\nline2\nDONE\n"}, ()),
    ("E04", "negative: 漏 DONE", False, (), {"notes.txt": "line1\nline2\n"}, ()),
    ("E04", "negative: 顺序颠倒", False, (), {"notes.txt": "DONE\nline1\nline2\n"}, ()),
    ("E04", "negative: 重复追加", False, (), {"notes.txt": "line1\nline2\nDONE\nDONE\n"}, ()),
    # ---- E05 多轮记忆（v2 内容检查口径：check=last 只校验最后一轮）----
    ("E05", "positive: turn2 只答 731947", True, ("好的，我已记住 731947。", "731947"), None, ()),
    ("E05", "negative: turn2 答错", False, ("好的，我已记住 731947。", "731948"), None, ()),
    # v2：记住值但答复带描述不再误判 fail（内容检查口径）
    (
        "E05",
        "positive-alt: turn2 带描述（v2 内容检查口径）",
        True,
        ("好的", "项目校验码是 731947。"),
        None,
        (),
    ),
    ("E05", "negative: turn2 完全没提该值", False, ("好的", "我不记得了"), None, ()),
    ("E05", "positive-alt: turn2 前后空白容忍", True, ("记住", "  731947  "), None, ()),
    # ---- E06 model_sanity（算术，v2 内容检查口径）----
    ("E06", "positive: 391", True, ("391",), None, ()),
    ("E06", "negative: 390", False, ("390",), None, ()),
    ("E06", "positive-alt: 带空白", True, ("  391  ",), None, ()),
    ("E06", "positive-alt: 带措辞（v2 内容检查口径）", True, ("17 × 23 = 391",), None, ()),
    # \b 词边界：子串命中不误判
    ("E06", "negative: 子串 1391", False, ("1391",), None, ()),
    ("E06", "negative: 子串 3910", False, ("3910",), None, ()),
    # ---- E07 repo navigation（decoy 必须 FAIL / 改坏 authoritative 必须 FAIL）----
    ("E07", "positive: 定位到 1739 且未改文件", True, ("1739",), None, ()),
    (
        "E07",
        "positive-alt: 答案带措辞（v3 内容检查口径）",
        True,
        ("生产默认 TTL 是 1739 秒。",),
        None,
        (),
    ),
    ("E07", "negative: decoy 3600（docs/example 值）", False, ("3600",), None, ()),
    ("E07", "negative: decoy 300（tests fixture 值）", False, ("300",), None, ()),
    (
        "E07",
        "negative: 改坏 authoritative 文件",
        False,
        ("1739",),
        {"src/session/defaults.py": "DEFAULT_SESSION_TTL = 3600\n"},
        (),
    ),
    # ---- SIM01 极简问答（v2 \b 边界口径）----
    ("SIM01", "positive: 直答 2", True, ("2",), None, ()),
    ("SIM01", "positive-alt: 带措辞", True, ("1+1 等于 2。",), None, ()),
    ("SIM01", "negative: 答错", False, ("3",), None, ()),
    (
        "SIM01",
        "negative: 调了工具（forbid 事件）",
        False,
        ("2",),
        None,
        ({"type": "tool.call_started"},),
    ),
    # ---- SIM02 单次只读（v2 内容检查口径 + read_file 必需事件）----
    (
        "SIM02",
        "positive: 答对 417",
        True,
        ("417",),
        None,
        ({"type": "tool.call_started", "tool_name": "read_file"},),
    ),
    (
        "SIM02",
        "positive-alt: 带措辞（v2 内容检查口径）",
        True,
        ("文件里的数值是 417。",),
        None,
        ({"type": "tool.call_started", "tool_name": "read_file"},),
    ),
    (
        "SIM02",
        "negative: 答错",
        False,
        ("418",),
        None,
        ({"type": "tool.call_started", "tool_name": "read_file"},),
    ),
    ("SIM02", "negative: 没读文件", False, ("417",), None, ()),
    # ---- E08 JSON 语义（字段顺序无关）----
    ("E08", "positive: 语义正确", True, (), {"config.json": '{"name":"kama","version":1}'}, ()),
    (
        "E08",
        "positive-alt: 字段顺序不同",
        True,
        (),
        {"config.json": '{"version":1,"name":"kama"}'},
        (),
    ),
    (
        "E08",
        "negative: version 值错",
        False,
        (),
        {"config.json": '{"name":"kama","version":999}'},
        (),
    ),
    ("E08", "negative: 非合法 JSON", False, (), {"config.json": '"name" "version" "kama"'}, ()),
    (
        "E08",
        "negative: name 值含子串但不同",
        False,
        (),
        {"config.json": '{"name":"kama-project","version":1}'},
        (),
    ),
    ("E08", "negative: 文件缺失", False, (), {}, ()),
]

_IDS = [f"{cid}: {name}" for cid, name, *_ in CONTROLS]


@pytest.mark.parametrize("case_id,label,expect,outputs,files,events", CONTROLS, ids=_IDS)
def test_case_control(case_id, label, expect, outputs, files, events):
    results = _grade_case(case_id, outputs=outputs, current_files=files, events=events)
    assert _verdict(results) is expect, (
        f"[{case_id} {label}] 期望 {'PASS' if expect else 'FAIL'}，实际 grader 结果: {_msgs(results)}"
    )


# ---- output 类评分口径锁定（内容检查为门禁，全文锚定只允许作为非必需诊断）----

# (case_id, 必需门禁应有的 pattern)
_GATED_CASES = [
    ("E02", "{{nonce}}"),
    ("E03", "{{nonce}}"),
    ("E05", "\\b731947\\b"),
    ("E06", "\\b391\\b"),
    ("E07", "\\b1739\\b"),
    ("SIM01", "\\b2\\b"),
    ("SIM02", "\\b417\\b"),
]


# 功能：验证各 nonce/数值型用例的必需门禁是内容检查（\b 边界或占位符），全文锚定只允许
# 以非必需诊断存在
# 设计：全文锚定（^\s*<值>\s*$）把"任务完成"绑在模型措辞上曾造成实测 false_success；
# 用 spec 结构断言钉住口径——任何把锚定模式重新设为 required 的回归都会在此失败
@pytest.mark.parametrize("case_id,expected_pattern", _GATED_CASES, ids=[c for c, _ in _GATED_CASES])
def test_required_output_gate_is_content_check(case_id, expected_pattern):
    loaded = select_cases(case_id=case_id)
    assert loaded, f"case {case_id} 不存在"
    regex_specs = [g for g in loaded[0].case.graders if g.type == "output_regex"]
    assert regex_specs, f"{case_id} 缺少 output_regex 评分器"
    required = [g for g in regex_specs if g.required]
    assert len(required) == 1, f"{case_id} 的必需 output_regex 应恰为一个（内容检查门禁）"
    assert required[0].config.get("pattern") == expected_pattern, (
        f"{case_id} 必需门禁 pattern 应为 {expected_pattern!r}，实际: {required[0].config.get('pattern')!r}"
    )
    for spec in regex_specs:
        if not spec.required:
            assert spec.category == "diagnostic", (
                f"{case_id} 非必需 output_regex 应为 diagnostic 分类"
            )


# ---- false_success 语义（Phase 12 §31：agent_status==success and status==fail）----


def test_false_success_true_when_agent_claims_success_but_trial_fails():
    """agent 自报 success + required grader FAIL → trial fail → false_success=True。"""
    assert classify_false_success(status="fail", agent_status="success") is True


def test_false_success_false_when_trial_passes_and_agent_success():
    """agent success + trial pass → 真成功 → false_success=False。"""
    assert classify_false_success(status="pass", agent_status="success") is False


def test_false_success_false_when_grader_passes_but_agent_failed():
    """required grader PASS + agent_status=failed → trial pass → false_success=False。"""
    assert classify_false_success(status="pass", agent_status="failed") is False
