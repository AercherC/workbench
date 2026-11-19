"""可信本地任务的真实文件、进程、Runner、Session 和批准合同。"""
from __future__ import annotations

import asyncio
import json
import subprocess
import sys

import pytest

from nanobot.agent.hook import AgentHookContext, AgentRunHookContext
from nanobot.agent.loop import AgentLoop
from nanobot.agent.tools.base import ToolResult
from nanobot.bus import MessageBus
from nanobot.bus.events import INBOUND_META_REPOSITORY_TASK, InboundMessage
from nanobot.providers.base import LLMProvider, LLMResponse, ToolCallRequest
from nanobot.tasks import host as module
from nanobot.tasks.host import TaskHost
from nanobot.tasks.local import LocalTaskEnvironment
from nanobot.tasks.observation import Observation, TaskMetrics
from nanobot.tasks.results import TaskToolResult
from nanobot.utils.llm_runtime import LLMRuntime

EDIT_PATH = "tqdm/contrib/__init__.py"
VERIFY = (sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider")


class LocalEnvironment(LocalTaskEnvironment):
    """注入固定夹具命令，其余使用生产本地执行路径。"""

    def __init__(self, workspace, paths):
        super().__init__(workspace, paths, VERIFY)


class RepairProvider(LLMProvider):
    """固定响应驱动真实 SDK 路径；不作为模型修复能力评分。"""

    def __init__(self, edit=True, edit_path=EDIT_PATH):
        super().__init__(provider_name="scripted")
        self.index, self.edit = 0, edit
        self.edit_path = edit_path

    def get_default_model(self):
        return 'scripted'

    async def chat(self, messages, tools=None, **kwargs):
        # 受限模型只收到任务上下文，普通工作台的绝对路径提示不进入会话。
        assert "Current project (JSON path):" not in json.dumps(messages)
        functions = {tool['function']['name']: tool['function'] for tool in tools or []}
        assert set(functions) == {'read_file', 'write_file', 'edit_file', 'list_dir', 'verify'}
        for name in ('edit_file', 'write_file'):
            assert 'apply_patch' not in functions[name]['description'].lower()
        self.index += 1
        if self.index == 1:
            return LLMResponse(content=None, tool_calls=[ToolCallRequest('read', 'read_file', {'path': self.edit_path})])
        if self.index == 2 and self.edit:
            return LLMResponse(content=None, tool_calls=[ToolCallRequest('edit', 'edit_file', {
                'path': self.edit_path, 'old_text': 'return []',
                'new_text': "file.write('progress'); return enumerate(values, start)"})])
        return LLMResponse(content='claimed success')


@pytest.fixture
def project(tmp_path, monkeypatch):
    """可控 git 仓库保护真实目标字节；不依赖机器现有任务或镜像。"""
    root = tmp_path / 'tqdm'
    (root / 'tqdm').mkdir(parents=True)
    (root / 'tqdm/__init__.py').write_text('')
    (root / EDIT_PATH).parent.mkdir(parents=True)
    (root / EDIT_PATH).write_text('def tenumerate(values, start=0, file=None, **kwargs):\n    return []\n')
    (root / 'test_public.py').write_text('from tqdm.contrib import tenumerate\ndef test_pairs():\n    assert list(tenumerate([1], start=4, file=type("O", (), {"write": lambda *a: None})())) == [(4,1)]\n')
    subprocess.run(['git', 'init', '-q', str(root)], check=True)
    subprocess.run(['git', '-C', str(root), 'add', '.'], check=True)
    subprocess.run(['git', '-C', str(root), '-c', 'user.name=Fixture', '-c', 'user.email=fixture@example.invalid', 'commit', '-qm', 'baseline'], check=True)
    return root


@pytest.mark.asyncio
async def test_delivery_is_frozen_verified_and_approved(tmp_path, project):
    host = TaskHost(tmp_path / 'host')
    host.register(project, edit_path=EDIT_PATH, goal="Repair tenumerate", verify=VERIFY)
    options = {'project': project, 'owner': 'websocket:one'}
    task = host.create(**options)['task_id']
    await host.turn(task, provider=RepairProvider(), environment_factory=LocalEnvironment, **options)
    # 新 Host 对象恢复同一 Session；继续只读不重复编辑。
    host = TaskHost(tmp_path / 'host')
    await host.turn(task, provider=RepairProvider(edit=False), environment_factory=LocalEnvironment, **options)
    result = await host.verify(task, environment_factory=LocalEnvironment, **options)
    assert result['status'] == 'verified'
    assert 'return []' in (project / EDIT_PATH).read_text()
    (host.workspace(task) / EDIT_PATH).write_text('not the frozen candidate')
    with pytest.raises(ValueError, match='does not belong'):
        host.preview(task, project=project, owner='websocket:other')
    with pytest.raises(ValueError, match='frozen delivery'):
        host.approve(task, delivery_id='wrong', **options)
    original = (project / EDIT_PATH).read_bytes()
    (project / EDIT_PATH).write_text('conflict')
    with pytest.raises(ValueError, match='baseline changed'):
        host.approve(task, delivery_id=result['delivery_id'], **options)
    (project / EDIT_PATH).write_bytes(original)
    assert host.approve(task, delivery_id=result['delivery_id'], **options)['status'] == 'applied'
    assert 'enumerate(values, start)' in (project / EDIT_PATH).read_text()
    assert host.approve(task, delivery_id=result['delivery_id'], **options)['status'] == 'applied'


@pytest.mark.asyncio
async def test_model_success_is_not_verification(tmp_path, project):
    host = TaskHost(tmp_path / 'host')
    host.register(project, edit_path=EDIT_PATH, goal="Repair tenumerate", verify=VERIFY)
    options = {'project': project, 'owner': 'websocket:one'}
    task = host.create(**options)['task_id']
    await host.turn(task, provider=RepairProvider(edit=False), environment_factory=LocalEnvironment, **options)
    result = await host.verify(task, environment_factory=LocalEnvironment, **options)
    assert result['status'] == 'verification_failed'
    with pytest.raises(ValueError, match='successful independent verification'):
        host.approve(task, delivery_id=result['delivery_id'], **options)
    await host.turn(task, provider=RepairProvider(), **options)
    repaired = await host.verify(task, **options)
    assert repaired['status'] == 'verified'
    assert host.approve(task, delivery_id=repaired['delivery_id'], **options)['status'] == 'applied'


class VerificationFeedbackProvider(RepairProvider):
    """首轮产生可运行但错误的候选，续修只接受实际验证提供的失败证据。"""

    def __init__(self, *, repair: bool = True, unchanged: bool = False, submit: bool = True):
        super().__init__()
        self.repair, self.closed = repair, False
        self.unchanged = unchanged
        self.submit = submit

    async def chat(self, messages, tools=None, **kwargs):
        assert not self.closed
        self.index += 1
        if self.index == 1:
            return LLMResponse(content=None, tool_calls=[ToolCallRequest(
                'candidate', 'edit_file', {
                    'path': EDIT_PATH,
                    'old_text': 'return []', 'new_text': 'return [(0, 1)]',
                },
            )])
        if not self.submit:
            return LLMResponse(content='Stopped before submitting.')
        if self.index == 2 or (self.unchanged and self.index == 3):
            return LLMResponse(content=None, tool_calls=[ToolCallRequest(f'submit-{self.index}', 'submit_candidate', {})])
        repair_step = 4 if self.unchanged else 3
        if self.index == repair_step:
            assert "Independent Host verification failed" in messages[-1]["content"]
            assert "AssertionError" in messages[-1]["content"]
            if self.unchanged:
                assert "Candidate unchanged" in messages[-1]["content"]
            if self.repair:
                return LLMResponse(content=None, tool_calls=[ToolCallRequest('repair', 'edit_file', {
                    'path': EDIT_PATH, 'old_text': 'return [(0, 1)]',
                    'new_text': "file.write('progress'); return enumerate(values, start)",
                })])
            return LLMResponse(content='Unable to repair.')
        if self.index == repair_step + 1:
            return LLMResponse(content=None, tool_calls=[
                ToolCallRequest('final-submit', 'submit_candidate', {}),
                ToolCallRequest('late-edit', 'edit_file', {
                    'path': EDIT_PATH, 'old_text': 'return enumerate(values, start)', 'new_text': 'return []',
                }),
            ])
        assert "Task execution unavailable" in messages[-1]["content"]
        return LLMResponse(content='claimed success')

    async def aclose(self):
        self.closed = True


@pytest.mark.asyncio
@pytest.mark.parametrize(('repair', 'unchanged', 'submit', 'expected', 'reason'), [
    (True, False, True, 'verified', 'passed'),
    (True, True, True, 'verified', 'passed'),
    (False, True, True, 'verification_failed', 'tests_failed'),
    (False, False, False, 'paused', 'not_submitted'),
])
async def test_autonomous_repair_uses_independent_feedback(tmp_path, project, repair, unchanged, submit, expected, reason):
    """同一失败候选复用证据，仍可换方法通过独立验证或在预算到期时结束。"""
    verification_count = 0

    class CountedEnvironment(LocalEnvironment):
        async def call(self, name, arguments):
            nonlocal verification_count
            if name == 'verify':
                verification_count += 1
            return await super().call(name, arguments)

    provider = VerificationFeedbackProvider(repair=repair, unchanged=unchanged, submit=submit)

    def runtime():
        return LLMRuntime.capture(provider, 'scripted', context_window_tokens=200000)

    host = TaskHost(tmp_path / 'host')
    host.register(project, edit_path=EDIT_PATH, goal='Repair tenumerate', verify=VERIFY)
    options = {'project': project, 'owner': 'websocket:one'}
    original = (project / EDIT_PATH).read_bytes()
    result = await host.run_autonomously(
        runtime_factory=runtime, environment_factory=CountedEnvironment, **options,
    )
    assert result['status'] == expected
    assert result['result']['autonomous'] == {'rounds': 1, 'stop_reason': reason}
    if submit:
        assert result['result']['verification']['exit_code'] == (0 if repair else 1)
        assert result['result']['verification']['candidate_digest'] == result['delivery_id']
    else:
        assert result['delivery_id'] is None
    assert verification_count == (2 if repair else int(submit))
    assert provider.closed
    assert (project / EDIT_PATH).read_bytes() == original
    assert 'AssertionError' not in json.dumps(result['result'])
    assert TaskHost(host.root).preview(result['task_id'], **options) == result
    if repair:
        assert 'enumerate(values, start)' in result['diff']


@pytest.mark.asyncio
async def test_autonomous_timeout_releases_host_without_passing_candidate(tmp_path, project):
    """总时限取消验证并释放操作锁，未知结果不能触发下一轮。"""
    entered = asyncio.Event()
    closed = asyncio.Event()

    class WaitingVerification(LocalEnvironment):
        async def call(self, name, arguments):
            if name == 'verify':
                entered.set()
                await asyncio.Future()
            return await super().call(name, arguments)

        async def aclose(self):
            await super().aclose()
            if entered.is_set():
                closed.set()

    host = TaskHost(tmp_path / 'host')
    host.register(project, edit_path=EDIT_PATH, goal='Repair tenumerate', verify=VERIFY)
    options = {'project': project, 'owner': 'websocket:one'}
    # 第二个注册项目由另一个 Host 句柄访问，覆盖 Gateway 与终端共用实例的场景。
    other = tmp_path / 'other'
    subprocess.run(['git', 'clone', '-q', str(project), str(other)], check=True)
    second_host = TaskHost(host.root)
    second_host.register(other, edit_path=EDIT_PATH, goal='Repair other project', verify=VERIFY)
    provider = VerificationFeedbackProvider()
    run = asyncio.create_task(host.run_autonomously(
        runtime_factory=lambda: LLMRuntime.capture(provider, 'scripted', context_window_tokens=200000),
        timeout_seconds=2, environment_factory=WaitingVerification, **options,
    ))
    await asyncio.wait_for(entered.wait(), 2)
    from filelock import Timeout

    with pytest.raises(Timeout):
        host.create(**options)
    with pytest.raises(Timeout):
        second_host.register(project / 'tqdm', edit_path='contrib/__init__.py', goal='Nested project', verify=VERIFY)
    assert second_host.create(other, options['owner'])['status'] == 'ready'
    result = await run
    assert closed.is_set()
    assert result['status'] == 'interrupted'
    assert result['result']['verification']['passed'] is False
    assert result['result']['autonomous'] == {'rounds': 1, 'stop_reason': 'time_limit'}
    assert host.create(**options)['status'] == 'ready'


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", ["replace", "commit"])
async def test_approval_resumes_the_same_frozen_delivery(tmp_path, project, monkeypatch, failure):
    """替换前失败保留原字节，替换后提交失败只需结算同一候选。"""
    root = tmp_path / "host"
    host = TaskHost(root)
    host.register(project, edit_path=EDIT_PATH, goal="Repair tenumerate", verify=VERIFY)
    options = {"project": project, "owner": "websocket:one"}
    task = host.create(**options)["task_id"]
    await host.turn(task, provider=RepairProvider(), **options)
    result = await host.verify(task, **options)
    target = project / EDIT_PATH
    original = target.read_bytes()
    candidate = host.load(task, **options)["candidate"]
    delivery = {"delivery_id": result["delivery_id"], **options}

    def interrupt(*args, **kwargs):
        raise OSError("injected approval interruption")

    update = host._update

    def interrupt_commit(task_id, **fields):
        if fields.get("status") == "applied":
            interrupt()
        update(task_id, **fields)

    with monkeypatch.context() as patch:
        if failure == "replace":
            patch.setattr(module, "replace_atomic", interrupt)
        else:
            patch.setattr(host, "_update", interrupt_commit)
        with pytest.raises(OSError, match="approval interruption"):
            host.approve(task, **delivery)
    assert host.preview(task, **options)["status"] == "applying"
    assert target.read_bytes() == (original if failure == "replace" else candidate)
    host = TaskHost(root)
    if failure == "commit":
        monkeypatch.setattr(module, "replace_atomic", interrupt)
    assert host.approve(task, **delivery)["status"] == "applied"
    assert target.read_bytes() == candidate


@pytest.mark.asyncio
@pytest.mark.parametrize('material', ['candidate', 'test', 'config_deleted', 'candidate_directory'])
async def test_verification_cannot_change_frozen_materials(tmp_path, project, material):
    """真实固定命令退出零仍须核对输入；冻结文件不能被验证副本的改动冒充。"""
    (project / 'settings.toml').write_text('enabled = true\n')
    subprocess.run(['git', '-C', str(project), 'add', '.'], check=True)
    subprocess.run(['git', '-C', str(project), '-c', 'user.name=Fixture', '-c',
                    'user.email=fixture@example.invalid', 'commit', '-qm', 'config'], check=True)
    mutations = {
        'candidate': f"p=Path({EDIT_PATH!r}); p.write_text(p.read_text().replace('return []', 'return enumerate(values, start)')) if 'return []' in p.read_text() else None; "
                     "import runpy; runpy.run_path('test_public.py')['test_pairs']()",
        'test': "Path('test_public.py').write_text('def test_pairs(): pass\\n'); "
                "import runpy; runpy.run_path('test_public.py')['test_pairs']()",
        'config_deleted': "Path('settings.toml').unlink()",
        'candidate_directory': f"p=Path({EDIT_PATH!r}); p.unlink(); p.mkdir()",
    }
    verify = (sys.executable, '-c', 'from pathlib import Path; ' + mutations[material])
    host = TaskHost(tmp_path / 'host')
    host.register(project, edit_path=EDIT_PATH, goal='Repair tenumerate', verify=verify)
    options = {'project': project, 'owner': 'websocket:one'}
    task = host.create(**options)['task_id']
    await host.turn(task, provider=RepairProvider(edit=False), **options)
    result = await host.verify(task, **options)
    assert result['status'] == 'verification_failed'
    assert result['result']['verification']['passed'] is False
    assert result['result']['verification']['reason'] == 'validation_materials_changed'
    with pytest.raises(ValueError, match='successful independent verification'):
        host.approve(task, delivery_id=result['delivery_id'], **options)
    assert 'return []' in (project / EDIT_PATH).read_text()
    assert 'assert list' in (project / 'test_public.py').read_text()
    assert (project / 'settings.toml').read_text() == 'enabled = true\n'
    if material == 'candidate':
        # 验证失败不污染工作副本，用户可显式 run 修正后重新冻结并批准。
        await host.turn(task, provider=RepairProvider(), **options)
        repaired = await host.verify(task, **options)
        assert repaired['status'] == 'verified'
        assert host.approve(task, delivery_id=repaired['delivery_id'], **options)['status'] == 'applied'


@pytest.mark.asyncio
@pytest.mark.parametrize('quote_path', [None, 'true'])
async def test_chinese_git_path_delivery_with_cache(tmp_path, project, quote_path):
    """中文和空格路径经真实 Git/工具/验证/批准闭环，新增缓存不改变输入身份。"""
    edit_path = '中文 目录/计算 文件.py'
    (project / edit_path).parent.mkdir()
    subprocess.run(['git', '-C', str(project), 'mv', EDIT_PATH, edit_path], check=True)
    subprocess.run(['git', '-C', str(project), '-c', 'user.name=Fixture', '-c',
                    'user.email=fixture@example.invalid', 'commit', '-qm', 'rename'], check=True)
    if quote_path:
        subprocess.run(['git', '-C', str(project), 'config', 'core.quotePath', quote_path], check=True)
    verify = (sys.executable, '-c',
              'import io, pathlib, py_compile, runpy, sys; '
              'py_compile.compile(sys.argv[1], doraise=True); '
              "pathlib.Path('.pytest_cache').mkdir(); "
              "pathlib.Path('report.txt').write_text('ok'); "
              "assert list(runpy.run_path(sys.argv[1])['tenumerate']([1], start=4, file=io.StringIO())) == [(4, 1)]",
              edit_path)
    host = TaskHost(tmp_path / 'host')
    host.register(project, edit_path=edit_path, goal='Repair tenumerate', verify=verify)
    options = {'project': project, 'owner': 'websocket:one'}
    task = host.create(**options)['task_id']
    await host.turn(task, provider=RepairProvider(edit_path=edit_path), **options)
    frozen = (host.workspace(task) / edit_path).read_bytes()
    result = await host.verify(task, **options)
    assert result['status'] == 'verified'
    assert edit_path in result['diff'] and '+    file.write' in result['diff']
    assert 'return []' in (project / edit_path).read_text()
    assert host.approve(task, delivery_id=result['delivery_id'], **options)['status'] == 'applied'
    assert (project / edit_path).read_bytes() == frozen


@pytest.mark.asyncio
@pytest.mark.parametrize('failure_mode', ['timeout', 'cleanup'])
async def test_independent_verification_interruption_never_passes(tmp_path, project, failure_mode):
    """独立验证超时或清理失败时，结果不得同时声称通过，也不得批准或继续。"""
    class Interrupted(LocalTaskEnvironment):
        def __init__(self, workspace, paths):
            command = 'import time; time.sleep(10)' if failure_mode == 'timeout' else 'pass'
            super().__init__(workspace, paths, (sys.executable, '-c', command), timeout=1)

        async def aclose(self):
            await super().aclose()
            if failure_mode == 'cleanup':
                raise RuntimeError('synthetic cleanup failure')

    host = TaskHost(tmp_path / 'host')
    host.register(project, edit_path=EDIT_PATH, goal='Repair tenumerate', verify=VERIFY)
    options = {'project': project, 'owner': 'websocket:one'}
    task = host.create(**options)['task_id']
    await host.turn(task, provider=RepairProvider(edit=False), **options)
    if failure_mode == 'cleanup':
        with pytest.raises(RuntimeError, match='synthetic cleanup failure'):
            await host.verify(task, environment_factory=Interrupted, **options)
    else:
        await host.verify(task, environment_factory=Interrupted, **options)
    result = host.preview(task, **options)
    assert result['status'] == 'interrupted'
    assert result['result']['verification']['passed'] is False
    assert result['result']['verification']['reason'] == ('timeout' if failure_mode == 'timeout' else 'backend_error')
    with pytest.raises(ValueError, match='successful independent verification'):
        host.approve(task, delivery_id=result['delivery_id'], **options)
    with pytest.raises(ValueError, match='cannot resume'):
        await host.turn(task, provider=RepairProvider(), **options)


@pytest.mark.asyncio
async def test_backend_failure_does_not_replay(tmp_path, project):
    class Broken(LocalEnvironment):
        async def start(self):
            raise RuntimeError('backend unavailable')
    host = TaskHost(tmp_path / 'host')
    host.register(project, edit_path=EDIT_PATH, goal="Repair tenumerate", verify=VERIFY)
    options = {'project': project, 'owner': 'websocket:one'}
    task = host.create(**options)['task_id']
    with pytest.raises(RuntimeError, match='backend unavailable'):
        await host.turn(task, provider=RepairProvider(), environment_factory=Broken, **options)
    assert host.preview(task, **options)['status'] == 'interrupted'
    with pytest.raises(ValueError, match='cannot resume'):
        await host.turn(task, provider=RepairProvider(), environment_factory=LocalEnvironment, **options)
    assert 'return []' in (project / EDIT_PATH).read_text()


@pytest.mark.asyncio
async def test_tool_metric_denominator_and_outage():
    class BrokenClient:
        def start_observation(self, **kwargs):
            raise RuntimeError('offline')
    observation = Observation()
    observation.client = BrokenClient()
    hook = TaskMetrics(observation, {'task_id': 'synthetic'})
    assert hook.summary()['success_rate'] is None  # 零调用不制造成功率。
    calls = [ToolCallRequest(str(i), 'exec', {}) for i in range(6)]
    context = AgentHookContext(iteration=1, messages=[], tool_calls=calls)
    await hook.before_execute_tools(context)
    await hook.before_execute_tools(context)  # 同轮 SDK/网络重试不能重复计逻辑调用。
    await hook.after_execute_tool(context, calls[0], None, {}, ToolResult('exit_code=0\n'))
    await hook.on_execute_tool_error(context, calls[1], None, {}, ToolResult.error('exit_code=1\n'))
    await hook.on_execute_tool_error(context, calls[2], None, {}, TaskToolResult('read-only file', status='denied', reason='policy_or_arguments'))
    await hook.on_execute_tool_error(context, calls[5], None, {}, RuntimeError('backend lost response'))
    context.tool_results = ['ok', 'bad', 'denied', 'Tool not found']
    await hook.after_iteration(context)
    await hook.on_finally(AgentRunHookContext(messages=[], exception=asyncio.CancelledError()))
    assert hook.summary()['counts'] == {'success': 1, 'failure': 1, 'denied': 2, 'cancelled': 1, 'unknown': 1}
    assert hook.summary()['success_rate'] == 1 / 6
    assert observation.status == 'unavailable'



@pytest.mark.asyncio
async def test_webui_command_owns_project_session_and_approval(tmp_path, project, monkeypatch):
    """经真实命令路由提交与读取；伪造 webui 标记不能进入 Host。"""
    from types import SimpleNamespace

    from nanobot.command.builtin import register_builtin_commands
    from nanobot.command.router import CommandContext, CommandRouter
    from nanobot.session.manager import Session

    host = TaskHost(tmp_path / 'host')
    host.register(project, edit_path=EDIT_PATH, goal="Repair tenumerate", verify=VERIFY)
    monkeypatch.setattr(module, 'home', lambda: tmp_path / 'host')
    router = CommandRouter()
    register_builtin_commands(router)
    msg = InboundMessage(channel='websocket', sender_id='user', chat_id='one', content='/task create',
                         metadata={'webui': True, 'workspace_scope': {'project_path': str(project), 'access_mode': 'restricted'}})
    ctx = CommandContext(msg=msg, session=Session(key=msg.session_key), key=msg.session_key,
                         raw=msg.content, loop=SimpleNamespace(workspace=project), is_user_turn=True)
    denied = await router.dispatch(ctx)
    assert 'direct WebUI user request' in denied.content
    msg.metadata[INBOUND_META_REPOSITORY_TASK] = True
    created = await router.dispatch(ctx)
    task = json.loads(created.content.split('```json\n')[1].split('\n```')[0])
    assert task['status'] == 'ready'
    ctx.raw = '/task status ' + task['task_id']
    status = await router.dispatch(ctx)
    assert task['session'] in status.content
    ctx.raw = '/task approve ' + task['task_id'] + ' fake'
    assert 'frozen delivery' in (await router.dispatch(ctx)).content
    from nanobot.config.schema import Config
    from nanobot.providers.factory import ProviderSnapshot

    monkeypatch.setattr('nanobot.config.loader.load_config', lambda: Config())
    providers = iter([RepairProvider(), RepairProvider(edit=False)])
    def snapshot(*args, **kwargs):
        """仅替换模型配置接缝，实际 Agent/文件/命令/Session 不替代。"""
        return ProviderSnapshot(next(providers), 'scripted', 200000, ())
    monkeypatch.setattr('nanobot.providers.factory.build_provider_snapshot', snapshot)
    ctx.runtime = LLMRuntime.capture(RepairProvider(), 'scripted', context_window_tokens=200000)
    for action in ('run', 'status', 'run', 'verify'):
        ctx.raw = '/task ' + action + ' ' + task['task_id']
        response = await router.dispatch(ctx)
        current = json.loads(response.content.split('```json\n')[1].split('\n```')[0])
        assert current['status'] == ('verified' if action == 'verify' else 'paused')
    assert '```diff' in response.content
    assert 'return []' in (project / EDIT_PATH).read_text()
    ctx.raw = '/task approve ' + task['task_id'] + ' ' + current['delivery_id']
    assert '"status": "applied"' in (await router.dispatch(ctx)).content
    assert 'enumerate(values, start)' in (project / EDIT_PATH).read_text()


@pytest.mark.asyncio
@pytest.mark.parametrize('scenario', ['trusted', 'untrusted', 'question', 'changed_goal'])
async def test_natural_language_repository_task_uses_agent_tool(tmp_path, project, monkeypatch, scenario):
    """自然语言走真实模型工具路由，完成结果与重复调用均由 Host 控制。"""
    goal = 'Repair tenumerate'
    host = TaskHost(tmp_path / 'host')
    host.register(project, edit_path=EDIT_PATH, goal=goal, verify=VERIFY)
    monkeypatch.setattr(module, 'home', lambda: host.root)
    repairs = []
    task_results = []

    def task_runtime():
        provider = VerificationFeedbackProvider()
        repairs.append(provider)
        return LLMRuntime.capture(provider, 'scripted', context_window_tokens=200000)

    monkeypatch.setattr(module, 'task_runtime_factory', lambda runtime: task_runtime)

    class ConversationProvider(RepairProvider):
        async def chat(self, messages, tools=None, **kwargs):
            self.index += 1
            if self.index == 1:
                current = messages[-1]['content']
                assert ('Registered repository task goal' in current) == (scenario != 'untrusted')
                assert any(tool['function']['name'] == 'run_repository_task' for tool in tools or [])
                if scenario == 'question':
                    return LLMResponse(content='tenumerate 为输入序列生成带序号的元素。')
                if scenario == 'changed_goal':
                    host.register(project, edit_path=EDIT_PATH, goal='Different repair', verify=VERIFY)
            if self.index == 2:
                if scenario == 'untrusted':
                    assert 'authorized persistent WebUI' in messages[-1]['content']
                    return LLMResponse(content='当前请求未授权仓库任务。')
                if scenario == 'changed_goal':
                    assert 'registered goal changed' in messages[-1]['content']
                    return LLMResponse(content='登记的目标已更新。')
                task_results.append(json.loads(messages[-1]['content']))
            if self.index <= 2:
                return LLMResponse(content=None, tool_calls=[ToolCallRequest(
                    f'run-{self.index}', 'run_repository_task', {'registered_goal': goal},
                )])
            task_results.append(json.loads(messages[-1]['content']))
            return LLMResponse(content='修复已通过独立验证。')

    loop = AgentLoop(bus=MessageBus(), provider=ConversationProvider(), workspace=project,
                     restrict_to_workspace=True)
    metadata = {'webui': True, 'workspace_scope': {'project_path': str(project), 'access_mode': 'restricted'}}
    if scenario != 'untrusted':
        metadata[INBOUND_META_REPOSITORY_TASK] = True
    prompt = 'tenumerate 是做什么的？' if scenario == 'question' else '请修复 tenumerate 并验证结果。'
    try:
        response = await loop._process_message(InboundMessage(
            channel='websocket', sender_id='user', chat_id='one', content=prompt, metadata=metadata,
        ))
    finally:
        await loop.aclose()
    assert response is not None
    assert 'return []' in (project / EDIT_PATH).read_text()
    if scenario == 'trusted':
        assert len(repairs) == 1
        first, repeated = task_results
        assert first == repeated
        assert first['status'] == 'verified'
        assert first['autonomous'] == {'rounds': 1, 'stop_reason': 'passed'}
        assert host.preview(first['task_id'], project=project, owner='websocket:one')['status'] == 'verified'
    else:
        assert not repairs
        with host.db() as db:
            assert db.execute('SELECT COUNT(*) FROM tasks').fetchone()[0] == 0



@pytest.mark.asyncio
async def test_runner_counts_registry_denial_and_execution_error(tmp_path, project):
    """真正经过 registry 的拒绝必须进入分母；未知工具不是成功分派。"""
    class MetricProvider(RepairProvider):
        async def chat(self, messages, tools=None, **kwargs):
            self.index += 1
            if self.index == 1:
                return LLMResponse(content=None, tool_calls=[
                    ToolCallRequest('unsupported', 'host_shell', {}),
                    ToolCallRequest('denied', 'edit_file', {'path': 'test_public.py', 'old_text': 'x', 'new_text': 'y'}),
                    ToolCallRequest('read', 'read_file', {'path': EDIT_PATH}),
                    ToolCallRequest('bad-exec', 'verify', {}),
                    ToolCallRequest('invalid', 'verify', {'command': 'arbitrary'}),
                    ToolCallRequest('outside', 'read_file', {'path': '../outside'}),
                ])
            return LLMResponse(content='finished')
    from contextlib import nullcontext

    scores = []
    class RecordingSpan:
        def end(self):
            pass
        def score(self, **kwargs):
            scores.append(kwargs)
    class RecordingClient:
        def start_as_current_observation(self, **kwargs):
            return nullcontext()
        def start_observation(self, **kwargs):
            return RecordingSpan()
    observation = Observation()
    observation.client = RecordingClient()
    host = TaskHost(tmp_path / 'host', observation=observation)
    host.register(project, edit_path=EDIT_PATH, goal="Repair tenumerate", verify=VERIFY)
    options = {'project': project, 'owner': 'websocket:one'}
    task = host.create(**options)['task_id']
    result = await host.turn(task, provider=MetricProvider(), environment_factory=LocalEnvironment, **options)
    assert result['status'] == 'paused'
    assert result['result']['counts'] == {'success': 1, 'failure': 1, 'denied': 4, 'cancelled': 0, 'unknown': 0}
    assert result['result']['success_rate'] == 1 / 6
    assert [score['name'] for score in scores] == ['tool_execution_success'] * 6
    assert sum(score['value'] for score in scores) / len(scores) == 1 / 6


def test_langfuse_sdk_exports_projected_metrics_without_bodies():
    """真实 SDK 使用内存 exporter；证明字段投影，不冒充平台已接收。"""
    import json
    import uuid

    langfuse = pytest.importorskip('langfuse')
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

    from nanobot.tasks.observation import mask_provider_body

    exporter = InMemorySpanExporter()
    public = 'pk-lf-synthetic-' + uuid.uuid4().hex
    client = langfuse.Langfuse(public_key=public, secret_key='synthetic-test-only',
                              base_url='http://127.0.0.1:1', span_exporter=exporter,
                              mask=mask_provider_body)
    identity = uuid.uuid4().hex
    observation = Observation()
    observation.client = client
    # 走真实出口：模型正文在任务 scope 内遮罩，手动操作的 metadata 在 scope 外也须投影。
    with observation.scope({'task_id': identity, 'session_id': 'task:' + identity}):
        shared = langfuse.get_client(public_key=public)
        generation = shared.start_observation(name='model', as_type='generation', input='synthetic-provider-body')
        generation.end()
    observation.event('task-turn', {'task_id': identity, 'status': 'success', 'command': ['synthetic-hidden-marker']})
    client.flush()
    rendered = json.dumps([dict(item.attributes) for item in exporter.get_finished_spans()])
    assert identity in rendered and 'success' in rendered
    assert 'synthetic-provider-body' not in rendered and 'synthetic-hidden-marker' not in rendered
    client.shutdown()

@pytest.mark.asyncio
@pytest.mark.parametrize('failure_mode', ['lost_reply', 'timeout'])
async def test_lost_edit_reply_blocks_remaining_tools_and_resume(tmp_path, project, failure_mode):
    """真实本地命令超时或已落地编辑丢回包后，同批工具与恢复必须阻断。"""
    executed = []
    class Interrupted(LocalEnvironment):
        def __init__(self, workspace, paths):
            super().__init__(workspace, paths)
            if failure_mode == 'timeout':
                self.verify = (sys.executable, '-c', 'import time; time.sleep(10)')
                self.timeout = 1

        async def call(self, name, arguments):
            executed.append(name)
            result = await super().call(name, arguments)
            if name == 'edit_file' and failure_mode == 'lost_reply':
                raise RuntimeError('synthetic lost reply after edit')
            return result

    class BatchProvider(RepairProvider):
        async def chat(self, messages, tools=None, **kwargs):
            response = await super().chat(messages, tools, **kwargs)
            if self.index == 2:
                response.tool_calls.extend([
                    ToolCallRequest('test', 'verify', {}),
                    ToolCallRequest('later', 'read_file', {'path': EDIT_PATH}),
                ])
            return response

    host = TaskHost(tmp_path / 'host')
    host.register(project, edit_path=EDIT_PATH, goal='Repair tenumerate', verify=VERIFY)
    options = {'project': project, 'owner': 'websocket:one'}
    task = host.create(**options)['task_id']
    result = await host.turn(task, provider=BatchProvider(), environment_factory=Interrupted, **options)
    assert result['status'] == 'interrupted'
    assert result['result']['reason'] == ('timeout' if failure_mode == 'timeout' else 'backend_error')
    assert executed == (['read_file', 'edit_file', 'verify'] if failure_mode == 'timeout' else ['read_file', 'edit_file'])
    assert 'enumerate(values, start)' in (host.workspace(task) / EDIT_PATH).read_text()
    host = TaskHost(tmp_path / 'host')
    with pytest.raises(ValueError, match='cannot resume'):
        await host.turn(task, provider=RepairProvider(edit=False), **options)
    assert 'return []' in (project / EDIT_PATH).read_text()


@pytest.mark.asyncio
async def test_autonomous_submission_after_lost_edit_is_denied(tmp_path, project):
    """同一批次的编辑回包丢失后，提交不得产生冻结候选或验证记录。"""
    class LostEdit(LocalEnvironment):
        async def call(self, name, arguments):
            result = await super().call(name, arguments)
            if name == 'edit_file':
                raise RuntimeError('lost edit reply')
            return result

    class BatchSubmit(VerificationFeedbackProvider):
        async def chat(self, messages, tools=None, **kwargs):
            if self.index:
                return LLMResponse(content='Stopped.')
            response = await super().chat(messages, tools, **kwargs)
            response.tool_calls.append(ToolCallRequest('submit', 'submit_candidate', {}))
            return response

    host = TaskHost(tmp_path / 'host')
    host.register(project, edit_path=EDIT_PATH, goal='Repair tenumerate', verify=VERIFY)
    result = await host.run_autonomously(
        project=project, owner='websocket:one', environment_factory=LostEdit,
        runtime_factory=lambda: LLMRuntime.capture(BatchSubmit(), 'scripted', context_window_tokens=200000),
    )
    assert result['status'] == 'interrupted'
    assert result['delivery_id'] is None
    assert 'verification' not in result['result']


@pytest.mark.asyncio
async def test_native_file_scope_fixed_verify_and_cancel(tmp_path):
    """入口约束覆盖原生写工具，固定非零可修正，取消只关闭任务自身进程。"""
    (tmp_path / 'allowed.py').write_text('original')
    (tmp_path / 'protected.py').write_text('protected')
    env = LocalTaskEnvironment(tmp_path, ('allowed.py',), (sys.executable, '-c', 'raise SystemExit(3)'))
    await env.start()
    try:
        for path in ('protected.py', '../outside.py'):
            assert (await env.call('write_file', {'path': path, 'content': 'bad'})).status == 'denied'
        assert (await env.call('verify', {'command': 'anything'})).status == 'denied'
        assert (await env.call('verify', {})).status == 'failure'
        assert env.interruption_reason is None
        await env.call('write_file', {'path': 'allowed.py', 'content': 'fixed'})
        assert (tmp_path / 'allowed.py').read_text() == 'fixed'
        env.verify = (sys.executable, '-c', 'import time; time.sleep(10)')
        running = asyncio.create_task(env.call('verify', {}))
        await asyncio.sleep(.3)
        running.cancel()
        with pytest.raises(asyncio.CancelledError):
            await running
    finally:
        await env.aclose()
    assert not await env.sessions.list(owner_session_key='task')


def test_registration_freezes_spec_and_rejects_legacy(tmp_path, project):
    """重新注册不改已有候选语义；旧状态保留数据并拒绝执行。"""
    host = TaskHost(tmp_path / 'host')
    (project / 'untracked.py').write_text('untracked')
    with pytest.raises(ValueError, match='must be tracked'):
        host.register(project, edit_path='untracked.py', goal='reject', verify=VERIFY)
    project_id = host.register(project, edit_path=EDIT_PATH, goal='original', verify=VERIFY)
    # 既有项目登记含退役字段时，目标查询和冻结任务仍可读取同一份规格。
    with host.db() as db:
        db.execute("UPDATE projects SET spec=json_set(spec, '$.learning_check', ?) WHERE id=?",
                   ('retired-check-project', project_id))
    assert TaskHost.registered_goal(host.root, project) == 'original'
    options = {'project': project, 'owner': 'websocket:one'}
    task = host.create(**options)['task_id']
    host.register(project, edit_path=EDIT_PATH, goal='new goal', verify=(sys.executable, '-V'))
    assert host.preview(task, **options)['goal'] == 'original'
    with host.db() as db:
        db.execute('UPDATE tasks SET spec=NULL WHERE id=?', (task,))
    with pytest.raises(ValueError, match='Legacy task'):
        host.preview(task, **options)
