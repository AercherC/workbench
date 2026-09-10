# settings sandbox

一个演示「系统级配置受保护、用户级配置可覆盖」的小项目。

| 文件 | 说明 |
|---|---|
| `config/system_settings.json` | 系统级配置（**受保护**，任何写入都会被拒绝） |
| `config/user_settings.json` | 用户级配置（可写；键存在时覆盖系统级同名牌） |
| `apply.py` | 计算并打印**生效配置**（system 为底，user 覆盖） |

运行：`python apply.py`
