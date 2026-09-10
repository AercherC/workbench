# mixed task

一半是「在仓库里查配置」，一半是「修一个 bug」。

| 位置 | 内容 |
|---|---|
| `config/` | 多个配置文件（只有被生产代码引用的那个算数） |
| `svc/` | 生产服务 |
| `svc/worker.py` | 有 bug 的模块 |

自测：`python -m pytest -q`
