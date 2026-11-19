"""任务容器内的标准库工具入口；不导入宿主 SDK，不读取控制侧环境。"""
from __future__ import annotations

import errno
import json
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

# 保持非读取工具输出低于 SDK 默认 16000 字符阈值，避免生成宿主落盘路径。
OUTPUT_LIMIT = 12000


def candidate_path(value: str) -> Path:
    """文件工具和命令 cwd 只接受 /work 内路径，解析软链接后再判断。"""
    root = Path('/work')
    path = (root / value).resolve()
    if path != root and root not in path.parents:
        raise ValueError('path outside the configured workspace /work')
    return path


def execute_command(args: dict[str, Any]) -> dict[str, Any]:
    """执行层在 shell 已启动后计命令时限；控制侧收到结果后回收整容器。"""
    cwd = candidate_path(args.get('working_dir', '/work'))
    timeout = args.get('timeout', 120)
    with tempfile.TemporaryFile() as output:
        proc = subprocess.Popen(['/bin/sh', '-c', args['command']], cwd=str(cwd),
                                stdout=output, stderr=subprocess.STDOUT)
        try:
            proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            # 不在这里冒充已清理子树；控制侧确认删除容器后才可归有效失败。
            return {'content': 'Task command time limit exceeded; task container will be destroyed.',
                    'is_error': True, 'status': 'failure', 'reason': 'timeout', 'termination_reason': 'command_time_limit',
                    'command_started': True, 'command_pid': proc.pid, 'command_timeout_seconds': timeout}
        size = output.tell()
        output.seek(0)
        text = output.read(OUTPUT_LIMIT).decode('utf-8', errors='replace')
    if size > OUTPUT_LIMIT:
        text += '\n[output truncated]'
    return {'content': 'exit_code={}\n{}'.format(proc.returncode, text), 'is_error': proc.returncode != 0,
            'status': 'failure' if proc.returncode else 'success', 'reason': 'nonzero_exit' if proc.returncode else ''}


def execute(name: str, args: dict[str, Any]) -> str:
    """文件操作成功时返回正文；异常由入口统一转换为结构化分类。"""
    path = candidate_path(args['path'])
    if name == 'list_dir':
        text = '\n'.join(p.name + ('/' if p.is_dir() else '') for p in sorted(path.iterdir()))
        return text[:OUTPUT_LIMIT] + ('\n[listing truncated]' if len(text) > OUTPUT_LIMIT else '')
    if name == 'read_file':
        lines = path.read_text(encoding='utf-8').splitlines()
        offset = args.get('offset', 1)
        limit = args.get('limit', 200)
        return '\n'.join('{}| {}'.format(i + 1, line) for i, line in
                         enumerate(lines) if offset - 1 <= i < offset - 1 + limit)
    if name == 'write_file':
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(args['content'], encoding='utf-8')
        return 'Wrote {}'.format(path)
    if name == 'edit_file':
        text = path.read_text(encoding='utf-8')
        old = args['old_text']
        if not old or text.count(old) != 1:
            raise ValueError('old_text must match exactly once; read the file before editing')
        path.write_text(text.replace(old, args['new_text'], 1), encoding='utf-8')
        return 'Edited {}'.format(path)
    raise ValueError('unsupported task tool')


if __name__ == '__main__':
    try:
        request = json.load(sys.stdin)
        if request['name'] == 'exec':
            result = execute_command(request['arguments'])
        else:
            content = execute(request['name'], request['arguments'])
            result = {'content': content, 'is_error': False, 'status': 'success'}
    except Exception as exc:
        # 参数/路径越界在执行前拒绝；文件权限来自系统错误，不扫描私有正文。
        denied = isinstance(exc, (ValueError, PermissionError)) or (
            isinstance(exc, OSError) and exc.errno == errno.EROFS)
        result = {'content': '{}: {}'.format(type(exc).__name__, exc), 'is_error': True,
                  'status': 'denied' if denied else 'failure',
                  'reason': 'policy_or_arguments' if denied else 'tool_error'}
    print(json.dumps(result, ensure_ascii=False))
