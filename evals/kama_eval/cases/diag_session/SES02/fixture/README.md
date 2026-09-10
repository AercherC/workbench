# metrics

按用户汇总金额的小工具。

| 文件 | 职责 |
|---|---|
| `metrics/store.py` | 读取 `data/events.json` |
| `metrics/summary.py` | `summarize(rows)` 按用户汇总（**待实现**） |

原始金额以**字符串**形式给出（避免 JSON 数字精度问题）。
