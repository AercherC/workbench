# reporting

一个极小的报表汇总工具。

| 文件 | 职责 |
|---|---|
| `reporting/core.py` | `load_rows` 读数据 / `build_summary` 汇总 |
| `reporting/cli.py` | 命令行输出 |

运行：`python -m reporting.cli`
自测：`python -m pytest -q`
