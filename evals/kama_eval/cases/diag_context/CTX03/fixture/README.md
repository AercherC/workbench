# auth sandbox

一个把多代鉴权实现放在一起的仓库（历史原因，多个目录名字很像）。

| 目录 | 说明 |
|---|---|
| `runtime/auth/` | **当前生产入口**（线上服务实际调用） |
| `auth_v2/` | 当前生产使用的一代实现 |
| `auth_v1/` | 上一代实现，已无生产代码引用 |
| `legacy_auth/` | 更早的实现，仅保留作对照 |
| `tests/auth_fixture/` | 测试夹具（数值不代表生产配置） |

自测：`python -m pytest -q`
