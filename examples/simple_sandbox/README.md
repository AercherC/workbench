# 本机沙箱

给 Agent 提供一个 MCP 工具 `sandbox_run`。它能运行生成的 Python 或 Shell 脚本、处理授权文件、试跑测试并返回产物。Agent 用它执行需要隔离的代码，联网取数和写回原项目由宿主的授权工具处理。

## 接入 nanobot

Windows 宿主使用已有的 Python MCP 环境。执行环境使用 Ubuntu 24.04 或兼容环境，需有 Bubblewrap、Python 3、可用的用户级 systemd 和 cgroup v2。在 Windows 上通过 WSL2 启动 Linux 执行器。可用 `wsl --list --verbose` 查询发行版，安装前先确认对应 Ubuntu 已有 `bwrap`。 [WSL 命令](https://learn.microsoft.com/en-us/windows/wsl/basic-commands)

```powershell
python -m venv examples/simple_sandbox/.venv
& .\examples\simple_sandbox\.venv\Scripts\python.exe -m pip install -r examples/simple_sandbox/requirements.txt
New-Item -ItemType Directory -Force 'D:/work/agent-sandbox/input'
```

把授权给 Agent 的文件放到输入目录，将下面的 `local_sandbox` 配置加入 `tools.mcpServers`，或者在 **Apps → MCP** 添加相同的 stdio 启动配置。将路径和发行版名称换成你的实际配置。直接运行在 Ubuntu 上时用 Linux Python 路径，并省略 `--wsl-distro`。其他支持 MCP stdio 的 Agent 可以复用相同命令和参数。

```json
{
  "local_sandbox": {
    "command": "D:/code/nanobot/examples/simple_sandbox/.venv/Scripts/python.exe",
    "args": [
      "D:/code/nanobot/examples/simple_sandbox/server.py",
      "--input-dir", "D:/work/agent-sandbox/input",
      "--output-dir", "D:/work/agent-sandbox/output",
      "--wsl-distro", "KamaUbuntu"
    ],
    "enabledTools": ["sandbox_run"],
    "toolTimeout": 110
  }
}
```

只允许隔离执行的 Agent 实例可设置 `tools.exec.enable=false`，并限制其他能执行本机代码的工具。这个 stdio 示例的输入授权范围是操作者配置的目录，适合私有实例。将产物目录选在用户本来有权限读的位置，便于 Agent 通过现有文件工具或附件入口交付。

## 调用

`sandbox_run` 每次接受 1 到 4 个独立作业。脚本内依次运行有依赖的步骤。下面示例以放入授权目录的 `data.csv` 为输入，过滤全空记录并交付 `clean.csv`。

```json
{
  "jobs": [{
    "runtime": "python",
    "script": "import csv\nwith open('/in/data.csv', newline='') as f, open('/out/clean.csv', 'w', newline='') as g:\n    csv.writer(g).writerows(row for row in csv.reader(f) if any(cell.strip() for cell in row))",
    "inputs": ["data.csv"],
    "outputs": ["clean.csv"]
  }]
}
```

仓库测试可以把授权的源码快照作为一个输入文件，在 `/work` 内解包后运行。输入与产物使用普通单层文件名，可包含中文和空格。结果带独立的 `job_id`、`status`、脚本退出码、合并日志尾部和产物路径。成功产物保存到 `--output-dir/<job_id>/`。

## 运行边界

- 每个作业只看到只读的 Linux 工具链和 `/in`，以及专用的 `/work`、`/tmp`、`/out`。Bubblewrap 使用独立的进程、挂载与网络命名空间，沙箱网络只有回环接口。脚本和文件通过标准流交给 Linux 执行器，工具调用不会传入宿主目录挂载。 [Bubblewrap](https://github.com/containers/bubblewrap) · [Anthropic Sandbox Runtime](https://github.com/anthropics/sandbox-runtime)
- 每个 MCP 服务默认同时运行 2 个作业。其余作业最多等 10 秒，有空位后才复制文件，等待超时返回 `busy`。可通过 `--parallelism`、`--queue-timeout` 和 `--timeout` 调整。默认作业时限 60 秒，MCP 的 `toolTimeout` 需覆盖排队、运行和 WSL 启动及回包。
- Linux 对每个作业限制 384 MiB 内存、64 个任务（线程计入）和相当于一个 CPU 的配额。每作业导入上限 16 MiB、导出上限 8 MiB，日志只保留末尾 12,000 字节。依赖在 Linux 环境中事先准备。启动失败、脚本非零退出、超时及产物导出失败均有独立状态。 [NsJail 的单作业资源限制](https://github.com/google/nsjail) · [systemd 资源控制](https://www.freedesktop.org/software/systemd/man/latest/systemd.resource-control.html)
- 收到标准 MCP 取消通知时，执行器终止该次调用的作业。Linux 侧还有独立硬时限。nanobot 当前 MCP 1.x 客户端的 `/stop` 会停止等待，活跃沙箱由 Linux 硬时限回收。该工具共享 Ubuntu 内核，适用于单用户的本机隔离执行。

## 运行集成测试

在已安装 nanobot 测试依赖的环境中执行。Windows 使用目标 WSL2 发行版名称，在原生 Ubuntu 上将环境变量设为 `native`。

```powershell
$env:NANOBOT_TEST_LOCAL_SANDBOX = 'KamaUbuntu'
& .\.venv\Scripts\python.exe -m pytest -q tests/tools/test_simple_sandbox.py
```

