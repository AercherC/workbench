# pipeline

一个极小的销售报表生成工具。

| 文件 | 职责 |
|---|---|
| `pipeline/loader.py` | 读取 `data/sales.json` → 行字典 |
| `pipeline/report.py` | 汇总渲染报表 |

自测：`python -m pytest -q`
