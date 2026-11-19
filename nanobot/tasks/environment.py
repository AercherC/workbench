"""历史题本使用的 Docker 五工具执行边界；产品 Host 使用显式本地模式。"""
from __future__ import annotations

import asyncio
import json
import uuid
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from nanobot.nanobot import Nanobot

from nanobot.agent.context import ContextBuilder
from nanobot.agent.tools.base import Tool, ToolResult
from nanobot.agent.tools.registry import ToolRegistry
from nanobot.tasks.results import TaskToolResult

VERSION = 'task-docker-v2'
TOOL_NAMES = ('read_file', 'write_file', 'edit_file', 'list_dir', 'exec')
SYSTEM_PROMPT = '''You are nanobot, repairing the supplied repository. All available tools execute in a Linux task container with Python 3.8.20 and /bin/sh. The only project tree is /work; relative file paths and command working_dir resolve there. Use Linux shell syntax and python -m pytest for public tests. File tools accept only paths under /work. The SDK/controller runs separately; its Windows paths are not tool paths. There is no Docker CLI/socket, network access, host shell, persistent shell session, or tool for starting a subagent. Each exec starts a fresh shell; cwd and shell variables do not persist. Background processes remain inside this container and are killed at task cleanup. A command timeout destroys the task container; do not retry side effects. Read files before editing, wait for results, and report public test failures accurately. Hidden tests and reference fixes are not available. Only modify implementation files allowed by the task. Finish with a concise account of the patch and public test results.'''


class TaskContext(ContextBuilder):
    """覆盖本评测系统环境说明，避免继承宿主平台、技能及宿主路径提示。"""

    def build_system_prompt(self, **_kwargs: object) -> str:
        return SYSTEM_PROMPT


class TaskTool(Tool):
    """注册表仍负责参数校验；工具副作用全部交给同一任务容器。"""
    _plugin_discoverable = False

    def __init__(self, environment: TaskEnvironment, name: str):
        self.environment = environment
        self._name = name

    @property
    def name(self) -> str:
        return self._name

    @property
    def description(self) -> str:
        descriptions = {
            'read_file': 'Read UTF-8 lines in /work. offset is 1-based; limit defaults to 200.',
            'write_file': 'Write UTF-8 content in /work, creating parent directories.',
            'edit_file': 'Replace exactly one occurrence of old_text in a UTF-8 file under /work.',
            'list_dir': 'List one directory under /work.',
            'exec': 'Execute /bin/sh command in /work using Python 3.8.20. No persistent session. Nonzero exit is feedback; timeout destroys the container.',
        }
        return descriptions[self.name]

    @property
    def parameters(self) -> dict[str, Any]:
        fields = {
            'read_file': {'path': {'type': 'string'}, 'offset': {'type': 'integer', 'minimum': 1},
                          'limit': {'type': 'integer', 'minimum': 1, 'maximum': 1000}},
            'write_file': {'path': {'type': 'string'}, 'content': {'type': 'string'}},
            'edit_file': {'path': {'type': 'string'}, 'old_text': {'type': 'string'}, 'new_text': {'type': 'string'}},
            'list_dir': {'path': {'type': 'string'}},
            'exec': {'command': {'type': 'string'}, 'working_dir': {'type': 'string'},
                     'timeout': {'type': 'number', 'minimum': 0.1, 'maximum': 120}},
        }
        required = {'read_file': ['path'], 'exec': ['command']}.get(self.name, list(fields[self.name]))
        return {'type': 'object', 'properties': fields[self.name], 'required': required, 'additionalProperties': False}

    async def execute(self, **kwargs: object) -> ToolResult:
        """生命周期归执行边界所有；失效后同批及后续轮次都不能再执行。"""
        env = self.environment
        if env.interruption_reason or not env.active:
            env.interruption_reason = env.interruption_reason or 'backend_error'
            return TaskToolResult('Task execution unavailable; inspect before continuing.',
                                  status='denied', reason='backend_error')
        try:
            return await env.call(self.name, kwargs)
        except BaseException as error:
            env.interruption_reason = 'cancelled' if isinstance(error, asyncio.CancelledError) else 'backend_error'
            env.active = False
            raise


class TaskEnvironment:
    """每 trial 只挂载候选副本；超时/取消后销毁整容器，不回退宿主。"""

    def __init__(self, workspace: Path, image: str, *, docker: str = 'docker', tmpfs_exec: bool = False,
                 writable_paths: tuple[str, ...] | None = None):
        """writable_paths 限定产品写挂载；None 保持旧题本合同，tmpfs_exec 由题本显式声明。"""
        self.workspace = workspace.resolve()
        self.image = image
        self.docker = docker
        # 扩展代码任务需执行临时hook脚本；旧题默认仍沿用原tmpfs挂载选项。
        self.tmpfs_exec = tmpfs_exec
        # 产品任务只开放 Host 指定的现有实现文件；Shell 同样受挂载权限约束。
        self.writable_paths = writable_paths
        self.name = 'nanobot-task-' + uuid.uuid4().hex[:12]
        self.active = False
        # 仅执行层置位，Host 不以观测 hook/平台状态判断可否恢复。
        self.interruption_reason: str | None = None
        self.owned = False
        self.evidence = {'version': VERSION, 'container': self.name, 'image': image,
                         'mount': '/work', 'tools': list(TOOL_NAMES), 'cleanup_confirmed': False}
        if tmpfs_exec:
            self.evidence['tmpfs_exec'] = True

    async def _docker(self, *args: str, data: bytes | None = None, timeout: float = 30) -> tuple[int, str]:
        """仅运行控制侧固定 Docker argv；取消时回收 CLI，容器由拥有者回收。"""
        proc = await asyncio.create_subprocess_exec(self.docker, *args, stdin=asyncio.subprocess.PIPE,
                    stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
        try:
            output, _ = await asyncio.wait_for(proc.communicate(data), timeout)
            assert proc.returncode is not None  # communicate 已回收进程，返回码必已确定。
            return proc.returncode, output.decode('utf-8', errors='replace')
        except BaseException:
            if proc.returncode is None:
                proc.kill()
            await proc.wait()
            raise

    async def start(self) -> None:
        """只用已存在镜像；只读根、无网络和无 socket，准备耗时不计入解题。"""
        self.owned = True
        try:
            mounts = ['--mount', f'type=bind,source={self.workspace},target=/work'
                      + (',readonly' if self.writable_paths is not None else '')]
            for relative in self.writable_paths or ():
                path = self.workspace / relative
                if path.resolve() != path or not path.is_file() or self.workspace not in path.parents:
                    raise ValueError('writable path must be an existing workspace file')
                # Linux bind 保留宿主 UID；只对允许文件开放容器非特权用户写入，其余树仍只读。
                path.chmod(0o666)
                mounts.extend(['--mount', f'type=bind,source={path},target=/work/{relative}'])
            code, output = await self._docker('run', '-d', '--pull=never', '--name', self.name,
                '--init', '--network=none', '--cpus=2', '--memory=512m', '--pids-limit=128',
                '--read-only', '--cap-drop=ALL', '--security-opt=no-new-privileges', '--user=65534:65534',
                '--tmpfs', '/tmp:rw,nosuid,nodev,size=64m,mode=1777' + (',exec' if self.tmpfs_exec else ''),
                *mounts, '-e', 'PYTHONDONTWRITEBYTECODE=1', '-w', '/work',
                self.image, 'python', '-I', '-c', 'import time; time.sleep(86400)')
            if code:
                raise RuntimeError('Task container startup failed: ' + output[:2000])
            code, output = await self._docker('inspect', self.name)
            if code:
                raise RuntimeError('Task container inspection failed: ' + output[:2000])
            info = json.loads(output)[0]
            self.evidence.update(image_id=info['Image'], mounts=info['Mounts'],
                                 network_mode=info['HostConfig']['NetworkMode'],
                                 user=info['Config']['User'],
                                 environment_names=[value.split('=', 1)[0] for value in info['Config']['Env']])
            self.active = True
        except BaseException as error:
            self.evidence['failure'] = type(error).__name__
            self.evidence['termination_reason'] = 'external_cancel' if isinstance(error, asyncio.CancelledError) else 'backend_start_error'
            await self.aclose()
            raise

    def install(self, bot: Nanobot) -> list[str]:
        """替换整个 registry，排除原生 exec_session/MCP/文件工具旁路。"""
        if not self.active:
            raise RuntimeError('Task container is unavailable')
        registry: ToolRegistry = bot._loop.tools  # pyright: ignore[reportPrivateUsage]
        for name in list(registry.tool_names):
            registry.unregister(name)
        for name in TOOL_NAMES:
            registry.register(TaskTool(self, name))
        bot._loop.context = TaskContext(self.workspace)  # pyright: ignore[reportPrivateUsage]
        return sorted(registry.tool_names)

    async def call(self, name: str, arguments: dict[str, Any]) -> ToolResult:
        """普通退出码回灌；后端故障、超时、取消都终止容器，禁止继续执行。"""
        if not self.active:
            raise RuntimeError('Task container is unavailable; no host fallback')
        worker = Path(__file__).with_name('task_env_worker.py').read_text(encoding='utf-8')
        try:
            code, output = await self._docker('exec', '-i', self.name, 'python', '-I', '-c', worker,
                data=json.dumps({'name': name, 'arguments': arguments}).encode(),
                # CLI 等待包含调度/传输，不能作为已启动命令自身耗时的证据。
                timeout=float(arguments.get('timeout', 120)) + 30)
            if code:
                raise RuntimeError('Task backend failed: ' + output[:2000])
            result = json.loads(output)
            if result.get('termination_reason') == 'command_time_limit' and result.get('command_started') is True:
                self.interruption_reason = 'timeout'
                self.evidence.update({key: result[key] for key in (
                    'termination_reason', 'command_started', 'command_pid', 'command_timeout_seconds')})
                await self.aclose()
            return TaskToolResult(result['content'], status=result['status'], reason=result.get('reason', ''))
        except BaseException as error:
            self.evidence['failure'] = type(error).__name__
            if 'termination_reason' not in self.evidence:
                self.evidence['termination_reason'] = 'external_cancel' if isinstance(error, asyncio.CancelledError) else 'backend_execution_error'
            await self.aclose()
            raise

    async def aclose(self) -> None:
        """强制删除整个任务容器，确认不存在后才允许独立评分。"""
        self.active = False
        if not self.owned:
            return
        try:
            await self._docker('rm', '-f', self.name, timeout=15)
            code, output = await self._docker('ps', '-a', '--filter', 'name=^/' + self.name + '$', '--format', '{{.Names}}', timeout=15)
            if code or output.strip():
                raise RuntimeError('Task container cleanup could not be confirmed')
        except BaseException as error:
            self.evidence['cleanup_error'] = type(error).__name__
            raise
        self.owned = False
        self.evidence['cleanup_confirmed'] = True
