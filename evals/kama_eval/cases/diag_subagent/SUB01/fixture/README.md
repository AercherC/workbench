# two modules

两个互不相关的模块各自有一个 bug。

| 文件 | 职责 |
|---|---|
| `modules/billing.py` | 折扣计算 |
| `modules/shipping.py` | 运费判断 |

自测：`python -m pytest -q`
