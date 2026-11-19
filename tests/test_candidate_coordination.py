"""在真实 Git 仓库中验证并行候选的接口与交付行为。"""

import json
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace

import pytest

from nanobot.bus.events import INBOUND_META_REPOSITORY_TASK, InboundMessage
from nanobot.command.builtin import register_builtin_commands
from nanobot.command.router import CommandContext, CommandRouter
from nanobot.providers.base import LLMProvider, LLMResponse, ToolCallRequest
from nanobot.session.manager import Session
from nanobot.tasks.integration import INTEGRATION_REF, IntegrationError, IntegrationHost
from nanobot.tasks.interfaces import analyze_candidates
from nanobot.utils.llm_runtime import LLMRuntime


def git(root: Path, *args: str) -> str:
    """测试仓库统一使用无外部依赖的提交身份。"""
    return subprocess.check_output(
        ["git", "-C", str(root), "-c", "user.name=Fixture", "-c",
         "user.email=fixture@example.invalid", *args], text=True,
    ).strip()


@pytest.fixture
def candidates(tmp_path):
    """候选分别修改定义和调用方，固定测试用例不参与两侧修改。"""
    root = tmp_path / "project"
    root.mkdir()
    git(root, "init", "-q", "-b", "main")
    (root / "fees.py").write_text("def fee(value, *, factor=2):\n    return value * factor\n", encoding="utf-8")
    (root / "order.py").write_text("def total(value):\n    return value * 2\n", encoding="utf-8")
    (root / "verify.py").write_text(
        "from fees import fee\nfrom order import total\nassert fee(5, factor=3) == 15\nassert total(5) == 10\n",
        encoding="utf-8",
    )
    git(root, "add", ".")
    git(root, "commit", "-qm", "baseline")
    base = git(root, "rev-parse", "HEAD")
    branches = {}
    for name, path, source in (
        ("breaking", "fees.py", "def fee(value, *, factor):\n    return value * factor\n"),
        ("compatible", "fees.py", "def fee(value, *, factor=2, offset=0):\n    return value * factor + offset\n"),
        ("consumer", "order.py", "from fees import fee\n\ndef total(value):\n    return fee(value)\n"),
    ):
        git(root, "switch", "-qc", name, base)
        (root / path).write_text(source, encoding="utf-8")
        git(root, "commit", "-qam", name)
        branches[name] = git(root, "rev-parse", "HEAD")
    git(root, "switch", "-q", "main")
    return root, base, branches


@pytest.mark.parametrize(("provider", "passes"), [("breaking", False), ("compatible", True)])
def test_parallel_candidates_can_merge_cleanly_with_different_runtime_results(candidates, provider, passes):
    """固定测试在候选单独执行时通过，组合才暴露接口失配。"""
    root, _, branches = candidates
    for branch in (provider, "consumer"):
        git(root, "switch", "-q", branch)
        subprocess.run([sys.executable, "-B", "verify.py"], cwd=root, check=True)
    git(root, "merge", "--no-edit", "--no-ff", branches[provider])
    result = subprocess.run([sys.executable, "-B", "verify.py"], cwd=root, capture_output=True, text=True)
    assert (result.returncode == 0) is passes
    if not passes:
        assert "missing 1 required keyword-only argument: 'factor'" in result.stderr


def test_detector_attributes_breakage_to_the_actual_call(candidates):
    """参数冲突证据可用于精确修订，且参数兼容时不阻塞。"""
    root, base, branches = candidates
    result = analyze_candidates(root, "consumer", "breaking")
    assert result.base == base and result.tree
    finding, = result.findings
    assert (finding.provider, finding.consumer) == (branches["breaking"], branches["consumer"])
    assert (finding.symbol, finding.path, finding.line) == ("fees.fee", "order.py", 4)
    assert finding.previous == "value, *, factor=2"
    assert finding.current == "value, *, factor"
    assert analyze_candidates(root, "consumer", "compatible").findings == ()


def test_unpacked_arguments_defer_to_combined_verification(candidates):
    root, _, _ = candidates
    git(root, "switch", "-q", "consumer")
    path = root / "order.py"
    path.write_text(path.read_text().replace("fee(value)", "fee(*[value])"), encoding="utf-8")
    git(root, "commit", "-qam", "dynamic call")
    result = analyze_candidates(root, "breaking", "consumer")
    assert result.tree and not result.findings
    assert result.unresolved == ("order.py:4",)


def test_text_conflict_has_no_integration_tree(candidates):
    root, _, _ = candidates
    git(root, "switch", "-q", "breaking")
    (root / "order.py").write_text("def total(value):\n    return value + value\n", encoding="utf-8")
    git(root, "commit", "-qam", "overlapping edit")
    result = analyze_candidates(root, "breaking", "consumer")
    assert result.tree is None and not result.findings


def test_moving_module_into_package_does_not_report_removed_api(candidates):
    root, base, _ = candidates
    git(root, "switch", "-qc", "moved", base)
    (root / "fees").mkdir()
    git(root, "mv", "fees.py", "fees/__init__.py")
    git(root, "commit", "-qm", "preserve API in package")
    result = analyze_candidates(root, "moved", "consumer")
    assert result.tree and not result.findings
    assert "fees.py" in result.unresolved


@pytest.mark.asyncio
async def test_rebound_public_name_defers_to_combined_tests(candidates, tmp_path):
    root, base, _ = candidates
    git(root, "switch", "-q", "breaking")
    path = root / "fees.py"
    path.write_text("from functools import partial\n" + path.read_text() + "\nfee = partial(fee, factor=2)\n",
                    encoding="utf-8")
    git(root, "commit", "-qam", "keep the old callable contract through partial")
    host = IntegrationHost(tmp_path / "host")
    host.register(root, base, (sys.executable, "-B", "verify.py"))
    result = await host.compare(root, "breaking", "consumer")
    assert result["analysis"]["findings"] == ()
    assert result["analysis"]["unresolved"] == ("fees.py",)
    assert result["combined_status"] == "verified"


@pytest.mark.asyncio
@pytest.mark.parametrize(("provider", "conflict"), [("breaking", True), ("compatible", False)])
async def test_compare_reports_detector_and_independent_combined_result(candidates, tmp_path, provider, conflict):
    root, base, _ = candidates
    host = IntegrationHost(tmp_path / "host")
    host.register(root, base, (sys.executable, "-B", "verify.py"))
    result = await host.compare(root, provider, "consumer")
    assert bool(result["analysis"]["findings"]) is conflict
    assert result["combined_status"] == ("blocked" if conflict else "verified")
    assert result["combined_reason"] == ("tests_failed" if conflict else "")
    assert git(root, "rev-parse", INTEGRATION_REF) == base


@pytest.mark.asyncio
async def test_stale_bench_rename_scenario(tmp_path):
    """改编 STALE-bench 的 phone2numeric 例子，两个文件分别提供和消费接口。"""
    root = tmp_path / "rename"
    root.mkdir()
    git(root, "init", "-q", "-b", "main")
    helper = root / "phone.py"
    caller = root / "clean.py"
    helper.write_text("def phone2numeric(value):\n    return value.replace('A', '2')\n", encoding="utf-8")
    caller.write_text("def clean(value):\n    return value.replace(' ', '').replace('A', '2')\n", encoding="utf-8")
    (root / "verify.py").write_text("from clean import clean\nassert clean('A A') == '22'\n", encoding="utf-8")
    git(root, "add", ".")
    git(root, "commit", "-qm", "baseline")
    git(root, "switch", "-qc", "provider")
    helper.write_text(helper.read_text().replace("phone2numeric", "phone_to_numeric"), encoding="utf-8")
    git(root, "commit", "-qam", "rename the interface")
    git(root, "switch", "-qc", "consumer", "main")
    caller.write_text("from phone import phone2numeric\n\ndef clean(value):\n"
                      "    return phone2numeric(value.replace(' ', ''))\n", encoding="utf-8")
    git(root, "commit", "-qam", "reuse the original helper")
    host = IntegrationHost(tmp_path / "host")
    host.register(root, "main", (sys.executable, "-B", "verify.py"))
    result = await host.compare(root, "provider", "consumer")
    finding, = result["analysis"]["findings"]
    assert (finding["symbol"], finding["reason"]) == ("phone.phone2numeric", "function_removed")
    assert result["combined_reason"] == "tests_failed"


@pytest.mark.asyncio
async def test_integration_rejects_stale_approval_and_verifies_again(candidates, tmp_path):
    root, base, _ = candidates
    host = IntegrationHost(tmp_path / "host")
    host.register(root, base, (sys.executable, "-B", "verify.py"))
    consumer, _, _ = await host.prepare(root, "B", "consumer")
    provider, _, _ = await host.prepare(root, "A", "breaking")
    assert consumer.status == provider.status == "verified"
    with pytest.raises(IntegrationError, match="does not belong"):
        host.approve(root, "B", provider.id)
    assert host.approve(root, "A", provider.id).status == "applied"
    assert git(root, "rev-parse", INTEGRATION_REF) == provider.combined
    assert git(root, "rev-parse", "HEAD") == base
    assert host.approve(root, "B", consumer.id).status == "stale"

    blocked, analysis, _ = await host.prepare(root, "B", "consumer")
    assert (blocked.status, blocked.reason) == ("blocked", "interface_conflict")
    assert analysis.findings[0].symbol == "fees.fee"
    git(root, "switch", "-q", "consumer")
    path = root / "order.py"
    path.write_text(path.read_text().replace("fee(value)", "fee(value, factor=2)"), encoding="utf-8")
    git(root, "commit", "-qam", "adapt to fee API")
    git(root, "switch", "-q", "main")
    fixed, _, _ = await host.prepare(root, "B", "consumer")
    assert fixed.status == "verified" and fixed.id != consumer.id
    assert "+    return fee(value, factor=2)" in host.preview(fixed)
    assert host.approve(root, "B", fixed.id).status == "applied"
    assert git(root, "rev-parse", INTEGRATION_REF) == fixed.combined
    assert git(root, "status", "--porcelain") == ""


@pytest.mark.asyncio
@pytest.mark.parametrize("after_ref_update", [False, True])
async def test_interrupted_approval_recovers_same_commit(candidates, tmp_path, monkeypatch, after_ref_update):
    from nanobot.tasks import integration

    root, base, _ = candidates
    state = tmp_path / "host"
    host = IntegrationHost(state)
    host.register(root, base, (sys.executable, "-B", "verify.py"))
    delivery, _, _ = await host.prepare(root, "A", "compatible")
    other, _, _ = await host.prepare(root, "B", "consumer")
    update = integration.git_result

    def interrupted(repo, *args):
        if args[0] == "update-ref":
            if after_ref_update:
                update(repo, *args).check_returncode()
            raise OSError("interrupted while updating the ref")
        return update(repo, *args)

    with monkeypatch.context() as patch:
        patch.setattr(integration, "git_result", interrupted)
        with pytest.raises(OSError, match="interrupted"):
            host.approve(root, "A", delivery.id)

    assert git(root, "rev-parse", INTEGRATION_REF) == (delivery.combined if after_ref_update else base)
    restarted = IntegrationHost(state)
    assert restarted.status(root, "A", delivery.id).status == "applying"
    with pytest.raises(IntegrationError, match="previous approval"):
        restarted.approve(root, "B", other.id)
    assert restarted.approve(root, "A", delivery.id).status == "applied"
    assert restarted.approve(root, "A", delivery.id).status == "applied"
    assert git(root, "rev-parse", INTEGRATION_REF) == delivery.combined
    assert restarted.approve(root, "B", other.id).status == "stale"


@pytest.mark.asyncio
async def test_zero_exit_cannot_approve_rewritten_validation_materials(candidates, tmp_path):
    root, base, _ = candidates
    host = IntegrationHost(tmp_path / "host")
    host.register(root, base, (sys.executable, "-B", "-c", "open('verify.py', 'w').write('')"))
    delivery, _, _ = await host.prepare(root, "A", "compatible")
    assert (delivery.status, delivery.reason) == ("blocked", "validation_materials_changed")
    with pytest.raises(IntegrationError, match="no current successful verification"):
        host.approve(root, "A", delivery.id)
    assert git(root, "rev-parse", INTEGRATION_REF) == base


@pytest.mark.asyncio
async def test_candidate_cannot_replace_operator_protected_tests(candidates, tmp_path):
    root, base, _ = candidates
    git(root, "switch", "-q", "consumer")
    (root / "verify.py").write_text("pass\n", encoding="utf-8")
    git(root, "commit", "-qam", "change validation inputs")
    host = IntegrationHost(tmp_path / "host")
    host.register(root, base, (sys.executable, "-B", "verify.py"), protect=("verify.py",))
    delivery, _, _ = await host.prepare(root, "B", "consumer")
    assert (delivery.status, delivery.reason) == ("blocked", "validation_materials_changed")
    assert delivery.combined is None
    comparison = await host.compare(root, base, "consumer")
    assert comparison["combined_reason"] == delivery.reason
    assert git(root, "rev-parse", INTEGRATION_REF) == base


@pytest.mark.asyncio
async def test_two_processes_cannot_advance_from_the_same_base(candidates, tmp_path):
    root, base, _ = candidates
    state = tmp_path / "host"
    host = IntegrationHost(state)
    host.register(root, base, (sys.executable, "-B", "verify.py"))
    first, _, _ = await host.prepare(root, "operator", "compatible")
    second, _, _ = await host.prepare(root, "operator", "consumer")

    def approve(delivery):
        return subprocess.run(
            [sys.executable, "-m", "nanobot.tasks.integration", str(root), "--state", str(state),
             "approve", delivery.id], capture_output=True, text=True,
        )

    with ThreadPoolExecutor(2) as workers:
        results = list(workers.map(approve, (first, second)))
    for delivery, result in zip((first, second), results, strict=True):
        if result.returncode:
            assert "could not be acquired" in result.stderr
            assert host.approve(root, "operator", delivery.id).status == "stale"
    outcomes = [host.status(root, "operator", item.id) for item in (first, second)]
    assert sorted(item.status for item in outcomes) == ["applied", "stale"]
    winner = next(item for item in outcomes if item.status == "applied")
    assert git(root, "rev-parse", INTEGRATION_REF) == winner.combined


class RepairProvider(LLMProvider):
    """脚本化模型检查收到的交接证据，并经真实工具提交修订。"""

    def __init__(self, replacement):
        super().__init__(provider_name="scripted")
        self.index = 0
        self.replacement = replacement

    def get_default_model(self):
        return "scripted"

    async def chat(self, messages, tools=None, **kwargs):
        assert "fees.fee" in str(messages) and "factor" in str(messages)
        assert {tool["function"]["name"] for tool in tools} == {
            "list_dir", "read_file", "write_file", "edit_file", "submit_candidate",
        }
        actions = [
            ToolCallRequest("read", "read_file", {"path": "order.py"}),
            ToolCallRequest("repair", "edit_file", {"path": "order.py", "old_text": "fee(value)",
                                                     "new_text": self.replacement}),
            ToolCallRequest("submit", "submit_candidate", {}),
        ]
        index = self.index
        self.index += 1
        return LLMResponse(content=None, tool_calls=[actions[index]]) if index < len(actions) else LLMResponse(
            content="Submitted candidate")


@pytest.mark.asyncio
@pytest.mark.parametrize("replacement", ["fee(value, factor=2)", "fee(value, factor=1)"])
async def test_webui_command_hands_off_conflict_and_requires_fresh_approval(
    candidates, tmp_path, monkeypatch, replacement,
):
    root, base, _ = candidates
    state = tmp_path / "host"
    host = IntegrationHost(state / "integration")
    host.register(root, base, (sys.executable, "-B", "verify.py"))
    monkeypatch.setattr("nanobot.tasks.host.home", lambda: state)
    runtime = LLMRuntime.capture(RepairProvider(replacement), "scripted", context_window_tokens=20000)
    monkeypatch.setattr("nanobot.tasks.host.task_runtime_factory", lambda runtime: lambda: runtime)
    router = CommandRouter()
    register_builtin_commands(router)

    async def dispatch(chat, action, trusted=True):
        content = f"/task integrate {action}"
        metadata = {"webui": True, "workspace_scope": {"project_path": str(root), "access_mode": "restricted"}}
        if trusted:
            metadata[INBOUND_META_REPOSITORY_TASK] = True
        message = InboundMessage(channel="websocket", sender_id="user", chat_id=chat, content=content, metadata=metadata)
        key = message.session_key
        response = await router.dispatch(CommandContext(msg=message, session=Session(key=key), key=key,
                                         raw=content, loop=SimpleNamespace(workspace=root), is_user_turn=True,
                                         runtime=runtime))
        return response.content

    def record(response):
        return json.loads(response.split("```json\n")[1].split("\n```")[0])

    assert "direct WebUI user" in await dispatch("B", "prepare consumer", trusted=False)
    original = record(await dispatch("B", "prepare consumer"))
    provider = record(await dispatch("A", "prepare breaking"))
    assert record(await dispatch("A", f"approve {provider['id']}"))["status"] == "applied"
    assert record(await dispatch("B", f"approve {original['id']}"))["status"] == "stale"
    blocked = record(await dispatch("B", "prepare consumer"))
    assert blocked["findings"][0]["symbol"] == "fees.fee"
    assert "does not belong" in await dispatch("A", f"repair {blocked['id']}")
    response = await dispatch("B", f"repair {blocked['id']}")
    repaired = record(response)
    if replacement.endswith("1)"):
        assert repaired["status"] == "blocked" and repaired["reason"] == "tests_failed"
        assert "AssertionError" in repaired["diagnostics"]
        assert "no current successful verification" in await dispatch("B", f"approve {repaired['id']}")
        assert git(root, "rev-parse", INTEGRATION_REF) == provider["combined"]
        return
    assert repaired["status"] == "verified" and "+    return fee(value, factor=2)" in response
    assert "does not belong" in await dispatch("A", f"approve {repaired['id']}")
    assert record(await dispatch("B", f"approve {repaired['id']}"))["status"] == "applied"
    assert git(root, "rev-parse", INTEGRATION_REF) == repaired["combined"]
