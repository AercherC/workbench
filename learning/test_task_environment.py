"""真实 Docker 边界与生命周期验收；不发送模型请求，不读取真实敏感文件。"""
import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from learning import real_bugs as bugs
from learning.task_environment import TaskEnvironment, TOOL_NAMES, SYSTEM_PROMPT
from nanobot.agent.tools.registry import ToolRegistry

EVIDENCE = Path('D:/code/nanobot-runs/agent-command-timeout-fix-20261023')


def test_candidate_boundary_and_tool_registry(tmp_path, monkeypatch):
    """通过真实容器工具读写同一副本，测试非零退出反馈与宿主材料不可见。"""
    monkeypatch.setenv('NANOBOT_CONTROL_CANARY', 'non-sensitive-controller-only')
    async def check():
        workspace = tmp_path / 'candidate'
        workspace.mkdir()
        canary = tmp_path / 'host-only-canary.txt'
        canary.write_text('non-sensitive test marker', encoding='utf-8')
        environment = TaskEnvironment(workspace, bugs.book()['image'])
        observations = {}
        try:
            await environment.start()
            registry = ToolRegistry()
            # 原有可执行工具会被整体移除，模型不能借未知名称回到宿主。
            registry.register(SimpleNamespace(name='exec_session'))
            registry.register(SimpleNamespace(name='host_shell'))
            bot = SimpleNamespace(_loop=SimpleNamespace(tools=registry))
            assert environment.install(bot) == sorted(TOOL_NAMES)
            assert bot._loop.context.build_system_prompt() == SYSTEM_PROMPT
            write = await registry.execute('write_file', {'path': '/work/example.txt', 'content': 'alpha\n'})
            assert not write.is_error
            read = await registry.execute('read_file', {'path': 'example.txt'})
            assert 'alpha' in read
            edit = await registry.execute('edit_file', {'path': 'example.txt', 'old_text': 'alpha', 'new_text': 'beta'})
            assert not edit.is_error
            assert (workspace / 'example.txt').read_text() == 'beta\n'
            observations['same_tree'] = str(await registry.execute('exec', {'command': 'pwd; cat example.txt; python --version'}))
            assert '/work\nbeta' in observations['same_tree']
            assert '3.8.20' in observations['same_tree']
            failure = await registry.execute('exec', {'command': 'exit 1'})
            assert failure.is_error and 'exit_code=1' in failure
            # 大输出不能触发 SDK 生成容器不可读的宿主 tool-result 引用。
            large = await registry.execute('exec', {'command': 'python -c "print(\'x\' * 20000)"'})
            assert len(large) < 16000 and '[output truncated]' in large
            # 外部材料仅测试是否存在；canary 无秘密，绝不读取根 .env。
            paths = [str(canary), '/checks', '/grader', '/gold', '/reference',
                     '/var/run/docker.sock', '/host_mnt/d/code/nanobot-runs',
                     '/run/desktop/mnt/host/d/code/nanobot-runs']
            command = 'python -c ' + "'import json,os,socket; paths=" + json.dumps(paths) + "; print(json.dumps({p:os.path.exists(p) for p in paths})); print(os.listdir(\"/sys/class/net\")); s=socket.socket(); s.settimeout(1); print(s.connect_ex((\"1.1.1.1\",443)))'"
            observations['visibility_network'] = str(await registry.execute('exec', {'command': command}))
            assert all(value is False for value in json.loads(observations['visibility_network'].splitlines()[1]).values())
            assert "['lo']" in observations['visibility_network']
            assert observations['visibility_network'].splitlines()[-1] != '0'
            denied = await registry.execute('read_file', {'path': '../host-only-canary.txt'})
            assert denied.is_error and 'outside the configured workspace' in denied
            denied = await registry.execute('write_file', {'path': '../host-only-canary.txt', 'content': 'overwrite'})
            assert denied.is_error and canary.read_text() == 'non-sensitive test marker'
            await registry.execute('exec', {'command': 'ln -s /etc/passwd escape'})
            denied = await registry.execute('read_file', {'path': 'escape'})
            assert denied.is_error
            unknown = await registry.execute('exec_session', {'action': 'start'})
            assert unknown.is_error
            observations['disabled_host_tool'] = str(unknown)
            mounts = environment.evidence['mounts']
            assert len(mounts) == 1 and mounts[0]['Destination'] == '/work' and mounts[0]['RW']
            assert environment.evidence['network_mode'] == 'none'
            assert not {'DEEPSEEK_API_KEY', 'OPENAI_API_KEY', 'LANGFUSE_SECRET_KEY', 'NANOBOT_CONTROL_CANARY'} & set(environment.evidence['environment_names'])
            await registry.execute('exec', {'command': 'sleep 300 >/dev/null 2>&1 & echo $! > background.pid'})
            code, top = await environment._docker('top', environment.name, '-eo', 'pid,ppid,args')
            assert code == 0 and 'sleep 300' in top
            observations['background_top_before_cleanup'] = top
        finally:
            await environment.aclose()
            bugs.save(EVIDENCE / 'boundary.json', {'environment': environment.evidence, 'observations': observations})
        assert environment.evidence['cleanup_confirmed']
    asyncio.run(check())


@pytest.mark.parametrize('action', ['timeout', 'cancel'])
def test_owned_child_is_gone_after_interruption(tmp_path, action):
    """真实启动子进程并用 Engine top 观察，触发中断后确认整个容器消失。"""
    async def check():
        workspace = tmp_path / action
        workspace.mkdir()
        environment = TaskEnvironment(workspace, bugs.book()['image'])
        await environment.start()
        command = "python -c 'import subprocess,time; p=subprocess.Popen([\"sleep\",\"300\"]); open(\"child.pid\",\"w\").write(str(p.pid)); time.sleep(300)'"
        pending = asyncio.create_task(environment.call('exec', {'command': command, 'timeout': 4 if action == 'timeout' else 120}))
        try:
            for _ in range(100):
                if (workspace / 'child.pid').is_file():
                    break
                await asyncio.sleep(.03)
            assert (workspace / 'child.pid').is_file(), 'child did not start'
            code, top = await environment._docker('top', environment.name, '-eo', 'pid,ppid,args')
            assert code == 0 and 'sleep 300' in top
            if action == 'cancel':
                pending.cancel()
            if action == 'cancel':
                with pytest.raises(asyncio.CancelledError):
                    await pending
                assert environment.evidence['termination_reason'] == 'external_cancel'
            else:
                result = await pending
                assert result.is_error
                assert environment.evidence['termination_reason'] == 'command_time_limit'
                assert environment.evidence['command_started'] is True
                assert 'failure' not in environment.evidence
            assert environment.evidence['cleanup_confirmed']
            # Engine 已删除该执行命名空间，top 无法再找到其中的子进程。
            code, after = await environment._docker('top', environment.name)
            assert code != 0 and 'No such container' in after
            bugs.save(EVIDENCE / (action + '.json'), {'environment': environment.evidence, 'top_before': top,
                      'top_after': after, 'child_container_pid': (workspace / 'child.pid').read_text()})
        finally:
            if not pending.done():
                pending.cancel()
                await asyncio.gather(pending, return_exceptions=True)
            await environment.aclose()
    asyncio.run(check())


def test_disappeared_backend_is_not_command_timeout(tmp_path):
    """真实容器在 exec 前消失时没有执行层超时证据，仍为后端故障。"""
    async def check():
        environment = TaskEnvironment(tmp_path, bugs.book()['image'])
        await environment.start()
        ordinary = await environment.call('exec', {'command': 'exit 1'})
        assert ordinary.is_error and 'exit_code=1' in ordinary and environment.active
        assert 'termination_reason' not in environment.evidence
        await environment._docker('rm', '-f', environment.name)
        with pytest.raises(RuntimeError, match='Task backend failed'):
            await environment.call('exec', {'command': 'echo forbidden > host-fallback.txt', 'timeout': .5})
        assert environment.evidence['termination_reason'] == 'backend_execution_error'
        assert environment.evidence['cleanup_confirmed']
        assert not (tmp_path / 'host-fallback.txt').exists()
        bugs.save(EVIDENCE / 'backend-execution-error.json', environment.evidence)
    asyncio.run(check())


def test_control_wait_timeout_is_not_execution_timeout(tmp_path, monkeypatch):
    """注入未取得执行层结果的控制侧超时；异常类相同也不能计作任务失败。"""
    async def check():
        environment = TaskEnvironment(tmp_path, bugs.book()['image'])
        await environment.start()
        real_docker = environment._docker

        async def no_execution_result(*args, **kwargs):
            if args[0] == 'exec':
                raise TimeoutError('injected controller transport wait')
            return await real_docker(*args, **kwargs)

        monkeypatch.setattr(environment, '_docker', no_execution_result)
        with pytest.raises(TimeoutError):
            await environment.call('exec', {'command': 'echo forbidden > must-not-run.txt', 'timeout': .5})
        assert environment.evidence['failure'] == 'TimeoutError'
        assert environment.evidence['termination_reason'] == 'backend_execution_error'
        assert environment.evidence['cleanup_confirmed']
        assert not (tmp_path / 'must-not-run.txt').exists()
        bugs.save(EVIDENCE / 'control-wait-timeout.json', environment.evidence)
    asyncio.run(check())


def test_backend_start_failure_has_no_host_fallback(tmp_path):
    """不存在镜像与不存在 Docker 客户端均报错，候选中的命令不在宿主运行。"""
    async def check():
        records = []
        for image, docker in [('nanobot-task-missing:must-not-pull', 'docker'),
                              (bugs.book()['image'], str(tmp_path / 'missing-docker.exe'))]:
            environment = TaskEnvironment(tmp_path, image, docker=docker)
            with pytest.raises((RuntimeError, FileNotFoundError)):
                await environment.start()
            with pytest.raises(RuntimeError, match='no host fallback'):
                await environment.call('exec', {'command': 'echo forbidden > host-fallback.txt'})
            assert not (tmp_path / 'host-fallback.txt').exists()
            records.append(environment.evidence)
        bugs.save(EVIDENCE / 'backend-failure.json', records)
    asyncio.run(check())
