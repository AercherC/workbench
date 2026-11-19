# Workbench

Workbench 是一个本地 Agent 工作台，提供模型对话、项目管理、工具调用和任务审批。

![Workbench 深色界面：左侧对话，右侧文档预览](images/workbench-webui.jpg)

## 功能

- **对话与记忆**　多模型配置、流式对话、分栏话题、会话历史和长期记忆。
- **工作区与工具**　项目工作区、侧边文件预览、文件操作、命令执行、MCP、技能和子 Agent。
- **沙箱执行**　Linux/macOS 可为 Shell 命令启用文件系统隔离。也可在「应用 → MCP」接入 `sandbox_run`，在文件、进程和网络隔离的环境中运行 Python 或 Shell 脚本，并返回指定产物。Windows 通过 WSL2 接入。[配置示例](examples/simple_sandbox/README.md)
- **任务与审批**　执行计划、Git 候选独立验证、差异预览和人工审批。
- **工单管理**　日志取证、GitHub Issue 检索、版本化草稿和发布审批。
- **自动化与接入**　定时任务、本地触发、WebUI、终端和聊天渠道。

## 快速开始

需要 Python 3.11 或更新版本。在项目根目录的虚拟环境中运行以下命令。

```sh
pip install -e .
workbench webui
```

首次启动时会使用 Bun 构建缺失的 WebUI 资源。打开浏览器后，在「设置 → 模型」配置模型。

基于 [HKUDS/nanobot](https://github.com/HKUDS/nanobot) 开发，沿用 [MIT 许可证](LICENSE)。第三方组件见[版权声明](THIRD_PARTY_NOTICES.md)。

<!-- contributors:start -->
<!-- contributors:end -->
