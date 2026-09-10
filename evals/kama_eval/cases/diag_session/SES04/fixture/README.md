# catalog

商品目录小项目。

| 文件 | 职责 |
|---|---|
| `catalog/model.py` | `Product` 数据结构 |
| `catalog/repository.py` | 内存仓储（按 sku 查询） |
| `catalog/cli.py` | 打印商品列表 |

自测：`python -m pytest -q`
运行：`python -m catalog.cli`
