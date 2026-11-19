# Workbench

Workbench 是基于 [nanobot](https://github.com/HKUDS/nanobot) 的本地 Agent 工作台，支持技术支持工单和可信 Git 仓库的代码修复。Agent 负责查证、起草或修改，用户在 WebUI 审核具体版本后批准写入。

![Workbench 界面](images/nanobot-workbench.png)

## 功能

- **客服工单**　按请求 ID 查日志，在指定 GitHub 仓库查相似 Issue，生成可复核的草稿。用户确认已预览的最新版本后，系统才提交 Issue。
- **仓库任务**　在任务副本生成修改，用固定命令独立验证。用户预览差异并批准后，系统核对原工作树版本再应用。验证进程使用当前用户权限，适用于可信本地项目。
- **Agent 运行时**　Python Gateway 统一管理会话、模型和工具。WebUI 与终端客户端共用后端，可接入 MCP 和常用聊天渠道。

## 快速开始

需要 Python 3.11+。创建并激活虚拟环境后，在项目根目录运行：

```sh
python -m pip install -e .
python -m nanobot webui
```

首次运行时，启动器会使用 Bun 构建缺失的 WebUI 资源。在浏览器的「设置 → 模型」配置 Provider 和模型，发送一条消息即可检查连接。见[快速开始](docs/quick-start.md)和[模型配置](docs/providers.md)。

<a id="architecture"></a>

## 文档

- [架构说明](docs/architecture.md)
- [仓库任务与审批](learning/README.md)
- [评测记录](learning/EVALUATION.md)
- [项目架构与面试问答](docs/interview-architecture.zh-CN.md)

基于 [HKUDS/nanobot](https://github.com/HKUDS/nanobot) 开发，沿用 [MIT 许可证](LICENSE)。第三方组件见[版权声明](THIRD_PARTY_NOTICES.md)。

<!-- contributors:start -->
<!-- contributors:end -->
